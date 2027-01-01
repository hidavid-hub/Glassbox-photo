/**
 * DupFinder Pro v9.11.0 — Standalone Dual-Monitor Library Inspector Pop-Out
 * Stays live-synced with the main Library window via BroadcastChannel + localStorage.
 * Strict CSP compliant: zero inline handlers, zero native dialogs.
 */
import { apiFetch, escapeHtml, showToast } from "./utils.js";
import { renderProHistogram } from "./compare.js";

const CHANNEL_NAME = "dupfinder-lib-inspector";
const STORAGE_KEY = "dupfinder.inspectorFocus";
const COLORS = ["Red", "Yellow", "Green", "Blue", "Purple"];

const dom = {
  filename: document.getElementById("pop-insp-filename"),
  btnRawHold: document.getElementById("btn-pop-insp-raw-hold"),
  btnHist: document.getElementById("btn-pop-insp-hist"),
  btnPeaking: document.getElementById("btn-pop-insp-peaking"),
  btnXmp: document.getElementById("btn-pop-insp-xmp"),
  btnAutoAdv: document.getElementById("btn-pop-insp-auto-adv"),
  btnPrev: document.getElementById("btn-pop-insp-prev"),
  counter: document.getElementById("pop-insp-counter"),
  btnNext: document.getElementById("btn-pop-insp-next"),
  btnOpen: document.getElementById("btn-pop-insp-open"),
  mediaWrap: document.getElementById("pop-insp-media-wrap"),
  img: document.getElementById("pop-insp-img"),
  rawPill: document.getElementById("pop-insp-raw-pill"),
  peakingCanvas: document.getElementById("pop-insp-peaking-canvas"),
  empty: document.getElementById("pop-insp-empty"),
  stars: document.getElementById("pop-insp-stars"),
  dots: document.getElementById("pop-insp-dots"),
  meta: document.getElementById("pop-insp-meta"),
  histCard: document.getElementById("pop-insp-hist-card"),
  histCanvas: document.getElementById("pop-insp-hist-canvas"),
  histBadge: document.getElementById("pop-insp-hist-badge"),
  xmpEditor: document.getElementById("pop-insp-xmp-editor"),
  xmpTitle: document.getElementById("pop-insp-xmp-title"),
  xmpCaption: document.getElementById("pop-insp-xmp-caption"),
  xmpTags: document.getElementById("pop-insp-xmp-tags"),
  btnXmpSave: document.getElementById("btn-pop-insp-xmp-save"),
};

let currentItem = null;
let itemList = [];
let currentIndex = -1;
let lastServerSeq = -1;
let showHistogram = false;
let showPeaking = false;
let showXmpEditor = false;
let autoAdvance = true;
let rawPreviewHeld = false;
const preloadRing = new Map();
let xmpFetchSeq = 0;
let xmpSaving = false;
const channel = typeof BroadcastChannel !== "undefined" ? new BroadcastChannel(CHANNEL_NAME) : null;

function buildPreviewUrl(path, rev = 0, raw = false) {
  return `/api/image?path=${encodeURIComponent(path)}&max_dim=1600&_pv=${Number(rev || 0)}${raw ? "&raw_preview=1" : ""}`;
}

function setRawPreviewHeld(active) {
  const next = Boolean(active && currentItem?.path);
  rawPreviewHeld = next;
  dom.rawPill?.classList.toggle("hidden", !rawPreviewHeld);
  dom.btnRawHold?.classList.toggle("active", rawPreviewHeld);
  dom.btnRawHold?.setAttribute("aria-pressed", String(rawPreviewHeld));
  if (currentItem?.path && dom.img) {
    const nextSrc = buildPreviewUrl(currentItem.path, Number(currentItem.previewRev || 0), rawPreviewHeld);
    if (dom.img.getAttribute("src") !== nextSrc) {
      dom.img.src = nextSrc;
    }
  }
}

function syncNavUI() {
  const total = itemList.length;
  if (dom.counter) {
    dom.counter.textContent = total > 0 && currentIndex >= 0 ? `${currentIndex + 1} / ${total}` : "0 / 0";
  }
  if (dom.btnPrev) dom.btnPrev.disabled = total <= 1 || currentIndex <= 0;
  if (dom.btnNext) dom.btnNext.disabled = total <= 1 || currentIndex < 0 || currentIndex >= total - 1;
}

function drawFocusPeaking(img, canvas) {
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

function clearPeakingCanvas() {
  if (!dom.peakingCanvas) return;
  const ctx = dom.peakingCanvas.getContext("2d");
  if (ctx) ctx.clearRect(0, 0, dom.peakingCanvas.width, dom.peakingCanvas.height);
}

function refreshVisualOverlays() {
  if (!currentItem || !dom.img || !dom.img.complete || dom.img.naturalWidth <= 0) return;
  if (showHistogram && dom.histCanvas) {
    renderProHistogram(dom.img, dom.histCanvas, dom.histBadge);
  }
  if (showPeaking && dom.peakingCanvas) {
    drawFocusPeaking(dom.img, dom.peakingCanvas);
  }
}

function setHistogramVisible(visible) {
  showHistogram = Boolean(visible);
  dom.btnHist?.classList.toggle("active", showHistogram);
  dom.btnHist?.setAttribute("aria-pressed", String(showHistogram));
  dom.histCard?.classList.toggle("hidden", !showHistogram);
  if (showHistogram) {
    refreshVisualOverlays();
  }
}

function setPeakingVisible(visible) {
  showPeaking = Boolean(visible);
  dom.btnPeaking?.classList.toggle("active", showPeaking);
  dom.btnPeaking?.setAttribute("aria-pressed", String(showPeaking));
  dom.peakingCanvas?.classList.toggle("hidden", !showPeaking);
  if (showPeaking) {
    refreshVisualOverlays();
  } else {
    clearPeakingCanvas();
  }
}

function populateXmpEditorFields(data) {
  if (dom.xmpTitle) dom.xmpTitle.value = String(data?.title ?? data?.xmp_title ?? "");
  if (dom.xmpCaption) dom.xmpCaption.value = String(data?.description ?? data?.xmp_description ?? "");
  const rawTags = data?.tags;
  if (dom.xmpTags) {
    if (Array.isArray(rawTags)) {
      dom.xmpTags.value = rawTags.map((t) => String(t || "").trim()).filter(Boolean).join(", ");
    } else if (typeof rawTags === "string") {
      dom.xmpTags.value = rawTags;
    } else {
      dom.xmpTags.value = "";
    }
  }
}

async function hydrateXmpEditorForCurrent() {
  if (!currentItem?.path) {
    populateXmpEditorFields(null);
    if (dom.btnXmpSave) dom.btnXmpSave.disabled = true;
    return;
  }
  populateXmpEditorFields(currentItem);
  if (dom.btnXmpSave) dom.btnXmpSave.disabled = xmpSaving;
  const path = currentItem.path;
  const seq = ++xmpFetchSeq;
  try {
    const res = await apiFetch(`/api/xmp/metadata?path=${encodeURIComponent(path)}`);
    if (seq !== xmpFetchSeq || currentItem?.path !== path) return;
    populateXmpEditorFields(res);
  } catch {
    // Keep item-level fallback values if sidecar fetch fails
  }
}

function setXmpEditorVisible(visible, { focus = false } = {}) {
  showXmpEditor = Boolean(visible);
  dom.btnXmp?.classList.toggle("active", showXmpEditor);
  dom.btnXmp?.setAttribute("aria-pressed", String(showXmpEditor));
  dom.xmpEditor?.classList.toggle("hidden", !showXmpEditor);
  if (showXmpEditor) {
    hydrateXmpEditorForCurrent();
    if (focus) {
      window.setTimeout(() => dom.xmpTitle?.focus(), 0);
    }
  }
}

async function saveInlineXmp() {
  if (!currentItem?.path || xmpSaving) return;
  const path = currentItem.path;
  const title = (dom.xmpTitle?.value || "").trim();
  const description = (dom.xmpCaption?.value || "").trim();
  const tags = (dom.xmpTags?.value || "")
    .split(",")
    .map((t) => t.trim())
    .filter(Boolean);

  xmpSaving = true;
  if (dom.btnXmpSave) {
    dom.btnXmpSave.disabled = true;
    dom.btnXmpSave.textContent = "Saving…";
  }
  try {
    await apiFetch("/api/xmp/metadata", {
      method: "POST",
      body: { paths: [path], title, description, tags },
    });
    const patch = { title, description, tags };
    currentItem.xmp_title = title;
    currentItem.xmp_description = description;
    currentItem.tags = tags;
    if (currentIndex >= 0 && itemList[currentIndex]?.path === path) {
      itemList[currentIndex].xmp_title = title;
      itemList[currentIndex].xmp_description = description;
      itemList[currentIndex].tags = tags;
    }
    renderItem(currentItem, { updateList: false, preserveXmpInputs: true });
    channel?.postMessage({ type: "xmp_updated", path, patch });
    apiFetch("/api/inspector/focus", {
      method: "POST",
      body: { item: { path }, source: "popout", xmp_patch: patch, focus: false },
    }).catch(() => {});
    showToast("Saved Title, Caption & Tags to .xmp", "success");
  } catch (err) {
    showToast(`XMP save failed: ${err.message}`, "error");
  } finally {
    xmpSaving = false;
    if (dom.btnXmpSave) {
      dom.btnXmpSave.disabled = !currentItem?.path;
      dom.btnXmpSave.textContent = "Save to .xmp";
    }
  }
}

function renderItem(item, { updateList = true, preserveXmpInputs = false } = {}) {
  const prevPath = currentItem?.path || "";
  if (updateList && item && Array.isArray(item.items) && item.items.length > 0) {
    itemList = item.items.map((it) => ({ ...it }));
    const idx =
      typeof item.index === "number" && item.index >= 0 && item.index < itemList.length
        ? item.index
        : itemList.findIndex((it) => it.path === item.path);
    currentIndex = idx >= 0 ? idx : 0;
  } else if (item && item.path && itemList.length > 0) {
    const idx = itemList.findIndex((it) => it.path === item.path);
    if (idx >= 0) currentIndex = idx;
  }
  currentItem = item && item.path ? { ...item } : null;
  syncNavUI();

  if (!currentItem) {
    setRawPreviewHeld(false);
    dom.filename.textContent = "Waiting for photo selection…";
    dom.btnOpen.disabled = true;
    dom.mediaWrap?.classList.add("hidden");
    dom.empty.classList.remove("hidden");
    dom.stars.innerHTML = "";
    dom.dots.innerHTML = "";
    dom.meta.innerHTML = "";
    clearPeakingCanvas();
    if (dom.btnXmpSave) dom.btnXmpSave.disabled = true;
    return;
  }

  const path = currentItem.path;
  const name = currentItem.filename || path.split(/[\\/]/).pop() || path;
  const rev = Number(currentItem.previewRev || 0);
  dom.filename.textContent = name;
  dom.filename.title = path;
  dom.btnOpen.disabled = false;
  if (dom.btnXmpSave) dom.btnXmpSave.disabled = xmpSaving;

  const nextSrc = buildPreviewUrl(path, rev, rawPreviewHeld);
  if (dom.img.getAttribute("src") !== nextSrc) {
    clearPeakingCanvas();
    dom.img.src = nextSrc;
  } else if (dom.img.complete && dom.img.naturalWidth > 0) {
    refreshVisualOverlays();
  }
  dom.img.alt = name;
  dom.mediaWrap?.classList.remove("hidden");
  dom.empty.classList.add("hidden");

  const rating = Number(currentItem.xmp_rating || 0);
  dom.stars.innerHTML = [1, 2, 3, 4, 5]
    .map(
      (s) =>
        `<button type="button" class="rev-q-star ${rating >= s ? "is-on" : ""}" data-pop-star="${s}" title="Set ${s}★ (key ${s})">&#9733;</button>`
    )
    .join("");

  const label = String(currentItem.xmp_label || "").trim().toLowerCase();
  dom.dots.innerHTML = COLORS.map(
    (c) =>
      `<button type="button" class="lib-q-dot lib-q-dot-${c.toLowerCase()} ${label === c.toLowerCase() ? "is-on" : ""}" data-pop-label="${c}" title="Label: ${c}" aria-label="${c} label"></button>`
  ).join("");

  const chips = [];
  if (currentItem.width && currentItem.height) chips.push(`${currentItem.width}×${currentItem.height}`);
  if (currentItem.camera) chips.push(currentItem.camera);
  if (currentItem.lens) chips.push(currentItem.lens);
  if (typeof currentItem.sharpness === "number") chips.push(`Sharpness: ${Math.round(currentItem.sharpness)}`);
  if (typeof currentItem.quality_score === "number") chips.push(`Quality: ${Math.round(currentItem.quality_score)}`);
  if (typeof currentItem.aesthetic_score === "number") chips.push(`Aesthetic: ${currentItem.aesthetic_score.toFixed(1)}`);
  if (typeof currentItem.taste_score === "number") chips.push(`Taste: ${Math.round(currentItem.taste_score)}%`);
  if (currentItem.xmp_title) chips.push(`Title: ${currentItem.xmp_title}`);

  dom.meta.innerHTML = chips
    .map((txt) => `<span class="insp-popout-chip">${escapeHtml(txt)}</span>`)
    .join("");

  if (showXmpEditor && (!preserveXmpInputs || prevPath !== path)) {
    hydrateXmpEditorForCurrent();
  }

  // Preload next 3 photos (+ previous 1) for zero-flash Fast-Cull stepping
  if (currentIndex >= 0 && itemList.length > 1) {
    for (const offset of [1, 2, 3, -1]) {
      const idx = currentIndex + offset;
      if (idx < 0 || idx >= itemList.length) continue;
      const nextIt = itemList[idx];
      if (!nextIt?.path) continue;
      const url = `/api/image?path=${encodeURIComponent(nextIt.path)}&max_dim=1600&_pv=${Number(nextIt.previewRev || 0)}`;
      if (preloadRing.has(url)) continue;
      if (preloadRing.size >= 8) {
        const oldest = preloadRing.keys().next().value;
        if (oldest) preloadRing.delete(oldest);
      }
      const pre = new Image();
      pre.decoding = "async";
      pre.src = url;
      preloadRing.set(url, pre);
    }
  }
}

function setAutoAdvance(enabled, { persist = true } = {}) {
  autoAdvance = Boolean(enabled);
  if (dom.btnAutoAdv) {
    dom.btnAutoAdv.classList.toggle("active", autoAdvance);
    dom.btnAutoAdv.setAttribute("aria-pressed", String(autoAdvance));
    dom.btnAutoAdv.textContent = autoAdvance ? "Auto-Advance: On" : "Auto-Advance";
  }
  if (persist) {
    apiFetch("/api/settings", {
      method: "PATCH",
      body: { loupe_auto_advance: autoAdvance },
    }).catch(() => {});
  }
}

function notifyMainWindowFocus(path) {
  if (!path) return;
  channel?.postMessage({ type: "popout_focus", path });
  apiFetch("/api/inspector/focus", {
    method: "POST",
    body: { item: { path }, source: "popout" },
  })
    .then((res) => {
      if (res && typeof res.seq === "number") {
        lastServerSeq = Math.max(lastServerSeq, res.seq);
      }
    })
    .catch(() => {});
}

function stepPhoto(delta) {
  if (itemList.length === 0) return;
  const nextIdx = Math.max(0, Math.min(itemList.length - 1, currentIndex + delta));
  if (nextIdx === currentIndex) return;
  currentIndex = nextIdx;
  const nextItem = itemList[currentIndex];
  if (nextItem) {
    renderItem(nextItem, { updateList: false });
    notifyMainWindowFocus(nextItem.path);
  }
}

async function applyQuickXmp(patch, { advanceIfPositive = false } = {}) {
  if (!currentItem?.path) return;
  const targetItem = currentItem;
  const path = targetItem.path;
  const prevRating = targetItem.xmp_rating;
  const prevLabel = targetItem.xmp_label;
  if ("rating" in patch) targetItem.xmp_rating = patch.rating;
  if ("label" in patch) targetItem.xmp_label = patch.label;
  if (currentIndex >= 0 && itemList[currentIndex]?.path === path) {
    if ("rating" in patch) itemList[currentIndex].xmp_rating = patch.rating;
    if ("label" in patch) itemList[currentIndex].xmp_label = patch.label;
  }

  const shouldStep =
    Boolean(advanceIfPositive) &&
    autoAdvance &&
    itemList.length > 1 &&
    currentIndex >= 0 &&
    currentIndex < itemList.length - 1;

  if (shouldStep) {
    stepPhoto(1);
  } else {
    renderItem(targetItem, { updateList: false, preserveXmpInputs: true });
  }

  try {
    await apiFetch("/api/xmp/metadata", {
      method: "POST",
      body: { paths: [path], ...patch },
    });
    const msg = { type: "xmp_updated", path, patch };
    channel?.postMessage(msg);
    apiFetch("/api/inspector/focus", {
      method: "POST",
      body: { item: { path }, source: "popout", xmp_patch: patch, focus: false },
    }).catch(() => {});
    showToast(
      "rating" in patch
        ? (patch.rating > 0 ? `Saved ${patch.rating}★ to .xmp` : "Cleared rating (.xmp)")
        : (patch.label ? `Saved ${patch.label} label to .xmp` : "Cleared label (.xmp)"),
      "success"
    );
  } catch (err) {
    if ("rating" in patch) targetItem.xmp_rating = prevRating;
    if ("label" in patch) targetItem.xmp_label = prevLabel;
    if (currentItem?.path === path) {
      renderItem(targetItem, { updateList: false, preserveXmpInputs: true });
    }
    showToast(`XMP update failed: ${err.message}`, "error");
  }
}

dom.img?.addEventListener("load", () => {
  refreshVisualOverlays();
});

dom.btnRawHold?.addEventListener("pointerdown", (e) => {
  e.preventDefault();
  setRawPreviewHeld(true);
});
["pointerup", "pointerleave", "pointercancel"].forEach((evName) => {
  dom.btnRawHold?.addEventListener(evName, () => {
    if (rawPreviewHeld) setRawPreviewHeld(false);
  });
});

dom.btnHist?.addEventListener("click", () => {
  setHistogramVisible(!showHistogram);
});

dom.btnPeaking?.addEventListener("click", () => {
  setPeakingVisible(!showPeaking);
});

dom.btnXmp?.addEventListener("click", () => {
  setXmpEditorVisible(!showXmpEditor, { focus: !showXmpEditor });
});

dom.btnAutoAdv?.addEventListener("click", () => {
  setAutoAdvance(!autoAdvance);
});

dom.btnXmpSave?.addEventListener("click", () => {
  saveInlineXmp();
});

[dom.xmpTitle, dom.xmpCaption, dom.xmpTags].forEach((inp) => {
  inp?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      saveInlineXmp();
    } else if (e.key === "Escape") {
      e.preventDefault();
      setXmpEditorVisible(false);
    }
  });
});

dom.stars.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-pop-star]");
  if (!btn || !currentItem) return;
  const val = Number(btn.dataset.popStar || 0);
  const next = Number(currentItem.xmp_rating || 0) === val ? 0 : val;
  applyQuickXmp({ rating: next }, { advanceIfPositive: next > 0 });
});

dom.dots.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-pop-label]");
  if (!btn || !currentItem) return;
  const val = String(btn.dataset.popLabel || "");
  const cur = String(currentItem.xmp_label || "").trim().toLowerCase();
  const next = cur === val.toLowerCase() ? "" : val;
  applyQuickXmp({ label: next }, { advanceIfPositive: Boolean(next) });
});

dom.btnPrev?.addEventListener("click", () => stepPhoto(-1));
dom.btnNext?.addEventListener("click", () => stepPhoto(1));

dom.btnOpen.addEventListener("click", async () => {
  if (!currentItem?.path) return;
  try {
    await apiFetch("/api/actions/open", { method: "POST", body: { path: currentItem.path } });
  } catch (err) {
    showToast(`Could not open file: ${err.message}`, "error");
  }
});

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const target = e.target;
  const tag = (target?.tagName || "").toUpperCase();
  const isTyping = tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable;

  if (e.key === "Escape" && showXmpEditor) {
    e.preventDefault();
    setXmpEditorVisible(false);
    return;
  }
  if (isTyping || !currentItem) return;

  if (e.key === "\\" || e.code === "Backslash") {
    e.preventDefault();
    if (!e.repeat) setRawPreviewHeld(true);
    return;
  }

  if (e.key === "t" || e.key === "T") {
    e.preventDefault();
    setXmpEditorVisible(!showXmpEditor, { focus: !showXmpEditor });
    return;
  }
  if (e.key === "ArrowRight" || e.key === "ArrowDown" || e.key === " ") {
    e.preventDefault();
    stepPhoto(1);
    return;
  }
  if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
    e.preventDefault();
    stepPhoto(-1);
    return;
  }
  if (e.key === "a" || e.key === "A") {
    e.preventDefault();
    setAutoAdvance(!autoAdvance);
    return;
  }
  if (e.key >= "1" && e.key <= "5") {
    const val = Number(e.key);
    const next = Number(currentItem.xmp_rating || 0) === val ? 0 : val;
    applyQuickXmp({ rating: next }, { advanceIfPositive: next > 0 });
    return;
  }
  if (e.key >= "6" && e.key <= "9") {
    const colorMap = { "6": "Red", "7": "Yellow", "8": "Green", "9": "Blue" };
    const chosen = colorMap[e.key];
    if (chosen) {
      const cur = String(currentItem.xmp_label || "").trim().toLowerCase();
      const next = cur === chosen.toLowerCase() ? "" : chosen;
      applyQuickXmp({ label: next }, { advanceIfPositive: Boolean(next) });
    }
  }
});

document.addEventListener("keyup", (e) => {
  if ((e.key === "\\" || e.code === "Backslash") && rawPreviewHeld) {
    setRawPreviewHeld(false);
  }
});

window.addEventListener("blur", () => {
  if (rawPreviewHeld) setRawPreviewHeld(false);
});

if (channel) {
  channel.addEventListener("message", (ev) => {
    const data = ev?.data;
    if (data && data.type === "focus" && data.item) {
      renderItem(data.item);
    }
  });
}

window.addEventListener("storage", (ev) => {
  if (ev.key === STORAGE_KEY && ev.newValue) {
    try {
      const parsed = JSON.parse(ev.newValue);
      if (parsed && parsed.path) renderItem(parsed);
    } catch {
      // ignore
    }
  }
});

// Load initial focused item from server (works across PyWebView <-> Browser profiles!) + localStorage fallback
async function pollServerFocus() {
  if (document.hidden) return;
  try {
    const res = await apiFetch("/api/inspector/focus");
    if (res && typeof res.seq === "number" && res.seq !== lastServerSeq) {
      lastServerSeq = res.seq;
      if (res.item && res.item.path) {
        renderItem(res.item);
      }
    }
  } catch {
    // ignore transient poll errors
  }
}

try {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (raw) {
    const parsed = JSON.parse(raw);
    if (parsed && parsed.path) renderItem(parsed);
  }
} catch {
  // ignore
}

apiFetch("/api/settings")
  .then((s) => {
    if (s && typeof s.loupe_auto_advance === "boolean") {
      setAutoAdvance(s.loupe_auto_advance, { persist: false });
    }
    const themeVal = String(s?.theme || localStorage.getItem("dupfinder_theme") || "dark").trim().toLowerCase();
    if (themeVal === "light" || themeVal === "gray" || themeVal === "dark") {
      document.documentElement.setAttribute("data-theme", themeVal);
    }
  })
  .catch(() => {});

pollServerFocus();
window.setInterval(pollServerFocus, 450);
