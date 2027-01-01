/**
 * GlassBox Photo — Touch-First Mobile & Tablet Companion App
 * Strict CSP compliant: zero inline handlers, zero native dialogs.
 */
(function () {
  "use strict";

  const VALID_COLOR_LABELS = ["Red", "Yellow", "Green", "Blue", "Purple"];
  const KEY_TO_COLOR = {
    "6": "Red",
    "7": "Yellow",
    "8": "Green",
    "9": "Blue",
  };
  const MAX_UNDO_STACK = 30;

  const state = {
    scope: "all",
    albumId: null,
    searchQuery: "",
    ratingMin: 0,
    colorLabel: "",
    items: [],
    total: 0,
    offset: 0,
    limit: 60,
    hasMore: false,
    selectMode: false,
    selectedPaths: new Set(),
    loupeIndex: -1,
    undoStack: [],
    undoBusy: false,
    toastTimer: null,
    searchDebounceTimer: null,
  };

  const zoom = {
    scale: 1,
    tx: 0,
    ty: 0,
  };

  const dom = {
    countPill: document.getElementById("m-count-pill"),
    btnUpload: document.getElementById("btn-m-upload"),
    inputUpload: document.getElementById("input-m-upload"),
    uploadBar: document.getElementById("m-upload-bar"),
    uploadBarText: document.getElementById("m-upload-bar-text"),
    uploadProgressFill: document.getElementById("m-upload-progress-fill"),
    btnSelectMode: document.getElementById("btn-m-select-mode"),
    btnDownloadZip: document.getElementById("btn-m-download-zip"),
    filters: document.getElementById("m-filters"),
    chipSession: document.getElementById("chip-m-session"),
    chipWinners: document.getElementById("chip-m-winners"),
    chipUnmarked: document.getElementById("chip-m-unmarked"),
    chipRejects: document.getElementById("chip-m-rejects"),
    selectAlbum: document.getElementById("select-m-album"),
    subfilterBar: document.getElementById("m-subfilter-bar"),
    inputSearch: document.getElementById("input-m-search"),
    btnSearchClear: document.getElementById("btn-m-search-clear"),
    selectRating: document.getElementById("select-m-rating"),
    selectColor: document.getElementById("select-m-color"),
    selectBar: document.getElementById("m-select-bar"),
    selectCount: document.getElementById("m-select-count"),
    btnZipSelected: document.getElementById("btn-m-zip-selected"),
    btnSelectCancel: document.getElementById("btn-m-select-cancel"),
    unpaired: document.getElementById("m-unpaired"),
    unpairedMsg: document.getElementById("m-unpaired-msg"),
    empty: document.getElementById("m-empty"),
    grid: document.getElementById("m-grid"),
    loadMoreWrap: document.getElementById("m-load-more-wrap"),
    btnLoadMore: document.getElementById("btn-m-load-more"),
    loupe: document.getElementById("m-loupe"),
    btnLoupeClose: document.getElementById("btn-m-loupe-close"),
    loupeMeta: document.getElementById("m-loupe-meta"),
    btnUndo: document.getElementById("btn-m-undo"),
    btnLoupeDownload: document.getElementById("btn-m-loupe-download"),
    loupeStage: document.getElementById("m-loupe-stage"),
    loupeImg: document.getElementById("m-loupe-img"),
    loupeZoomPill: document.getElementById("m-loupe-zoom-pill"),
    swipeWin: document.getElementById("m-swipe-win"),
    swipeRej: document.getElementById("m-swipe-rej"),
    starsRow: document.getElementById("m-stars-row"),
    colorRow: document.getElementById("m-color-row"),
    btnPrev: document.getElementById("btn-m-prev"),
    btnReject: document.getElementById("btn-m-reject"),
    btnWinner: document.getElementById("btn-m-winner"),
    btnNext: document.getElementById("btn-m-next"),
    toast: document.getElementById("m-toast"),
  };

  function itemPath(item) {
    if (!item) return "";
    return String(item.path || item.canonical_path || "");
  }

  function normalizeMark(raw) {
    const m = String(raw || "").trim().toLowerCase();
    if (m === "winner") return "winner";
    if (m === "reject" || m === "loser") return "reject";
    return "";
  }

  function normalizeColorLabel(raw) {
    const s = String(raw || "").trim().toLowerCase();
    for (const c of VALID_COLOR_LABELS) {
      if (c.toLowerCase() === s) return c;
    }
    return "";
  }

  function showToast(msg) {
    if (!dom.toast) return;
    dom.toast.textContent = msg;
    dom.toast.classList.remove("hidden");
    if (state.toastTimer) window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      dom.toast.classList.add("hidden");
    }, 2400);
  }

  function previewUrl(path, maxDim) {
    return `/mobile/api/preview?path=${encodeURIComponent(path)}&max_dim=${maxDim}`;
  }

  function downloadUrl(path) {
    return `/mobile/api/download?path=${encodeURIComponent(path)}`;
  }

  async function mobileFetch(url, opts) {
    const res = await fetch(url, {
      credentials: "same-origin",
      headers: opts && opts.body ? { "Content-Type": "application/json" } : undefined,
      method: (opts && opts.method) || "GET",
      body: opts && opts.body ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401) {
      showUnpaired("Session disconnected or expired. Scan a fresh QR code in GlassBox Photo on your PC.");
      throw new Error("Unauthorized");
    }
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        if (j && j.detail) detail = String(j.detail);
      } catch (_e) {
        // ignore
      }
      throw new Error(detail);
    }
    return res.json();
  }

  function showUnpaired(msg) {
    dom.loupe.classList.add("hidden");
    dom.grid.innerHTML = "";
    dom.empty.classList.add("hidden");
    dom.loadMoreWrap.classList.add("hidden");
    dom.unpaired.classList.remove("hidden");
    if (dom.unpairedMsg && msg) dom.unpairedMsg.textContent = msg;
    if (dom.countPill) dom.countPill.textContent = "Disconnected";
  }

  function updateUndoButton() {
    if (!dom.btnUndo) return;
    dom.btnUndo.disabled = state.undoBusy || state.undoStack.length === 0;
  }

  function pushUndoEntry(entry) {
    if (!entry || !entry.path) return;
    if (state.undoStack.length >= MAX_UNDO_STACK) {
      state.undoStack.shift();
    }
    state.undoStack.push(entry);
    updateUndoButton();
  }

  function updateSelectBar() {
    const count = state.selectedPaths.size;
    dom.btnSelectMode.classList.toggle("active", state.selectMode);
    dom.selectBar.classList.toggle("hidden", !state.selectMode);
    dom.selectCount.textContent = `${count} selected`;
    dom.btnZipSelected.disabled = count === 0;
  }

  function renderGrid(append) {
    if (!append) dom.grid.innerHTML = "";
    dom.unpaired.classList.add("hidden");
    dom.empty.classList.toggle("hidden", state.items.length > 0);
    dom.loadMoreWrap.classList.toggle("hidden", !state.hasMore);

    const frag = document.createDocumentFragment();
    const startIdx = append ? dom.grid.children.length : 0;
    for (let i = startIdx; i < state.items.length; i += 1) {
      const item = state.items[i];
      const p = itemPath(item);
      const card = document.createElement("div");
      card.className = "m-card";
      card.dataset.index = String(i);
      card.dataset.path = p;
      applyCardState(card, item);

      const img = document.createElement("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.src = previewUrl(p, 480);
      img.alt = item.filename || "Photo";
      card.appendChild(img);

      const badges = document.createElement("div");
      badges.className = "m-card-badges";
      card.appendChild(badges);
      renderCardBadges(badges, item);

      if (state.selectMode) {
        const chk = document.createElement("div");
        chk.className = "m-select-check";
        chk.textContent = state.selectedPaths.has(p) ? "✓" : "";
        card.appendChild(chk);
      }

      frag.appendChild(card);
    }
    dom.grid.appendChild(frag);
  }

  function applyCardState(card, item) {
    const p = itemPath(item);
    const mark = normalizeMark(item.survey_mark);
    card.classList.toggle("is-winner", mark === "winner");
    card.classList.toggle("is-reject", mark === "reject");
    card.classList.toggle("is-selected", state.selectedPaths.has(p));
  }

  function renderCardBadges(container, item) {
    container.innerHTML = "";
    const colorLbl = normalizeColorLabel(item.xmp_label);
    if (colorLbl) {
      const dot = document.createElement("span");
      dot.className = `m-card-color-dot is-${colorLbl.toLowerCase()}`;
      dot.title = `${colorLbl} label`;
      container.appendChild(dot);
    }
    const mark = normalizeMark(item.survey_mark);
    if (mark === "winner") {
      const b = document.createElement("span");
      b.className = "m-badge m-badge-win";
      b.textContent = "★";
      container.appendChild(b);
    } else if (mark === "reject") {
      const b = document.createElement("span");
      b.className = "m-badge m-badge-rej";
      b.textContent = "✕";
      container.appendChild(b);
    }
    if (Number(item.xmp_rating || 0) > 0) {
      const r = document.createElement("span");
      r.className = "m-badge m-badge-star";
      r.textContent = `${item.xmp_rating}★`;
      container.appendChild(r);
    }
  }

  function refreshCardAt(index) {
    const item = state.items[index];
    if (!item) return;
    const card = dom.grid.querySelector(`.m-card[data-index="${index}"]`);
    if (!card) return;
    const p = itemPath(item);
    applyCardState(card, item);
    const badges = card.querySelector(".m-card-badges");
    if (badges) renderCardBadges(badges, item);
    const chk = card.querySelector(".m-select-check");
    if (chk) chk.textContent = state.selectedPaths.has(p) ? "✓" : "";
  }

  async function loadStatus() {
    const st = await mobileFetch("/mobile/api/status");
    const libTotal = Number(st.total_library_items ?? st.library_total ?? 0);
    const sessCount = Number(st.session_count || 0);
    const winnersCount = Number(st.winners_count || 0);
    const rejectsCount = st.rejects_count != null ? Number(st.rejects_count) : null;
    const unmarkedCount = st.unmarked_count != null ? Number(st.unmarked_count) : null;

    if (dom.countPill) {
      dom.countPill.textContent = sessCount > 0 && libTotal === 0
        ? `Session: ${sessCount.toLocaleString()} · ★${winnersCount}`
        : `${libTotal.toLocaleString()} · ★${winnersCount}`;
    }
    if (dom.chipSession) {
      dom.chipSession.classList.toggle("hidden", sessCount <= 0);
      dom.chipSession.textContent = sessCount > 0 ? `Session (${sessCount})` : "Session";
    }
    if (dom.chipWinners) {
      dom.chipWinners.textContent = winnersCount > 0 ? `★ Winners (${winnersCount})` : "★ Winners";
    }
    if (dom.chipUnmarked) {
      dom.chipUnmarked.textContent = unmarkedCount != null ? `Unmarked (${unmarkedCount.toLocaleString()})` : "Unmarked";
    }
    if (dom.chipRejects && rejectsCount != null) {
      dom.chipRejects.textContent = rejectsCount > 0 ? `✕ Rejects (${rejectsCount})` : "✕ Rejects";
    }
    if (libTotal === 0 && sessCount > 0 && state.scope === "all") {
      state.scope = "session";
      dom.filters.querySelectorAll(".m-chip").forEach((c) => {
        c.classList.toggle("active", c.getAttribute("data-scope") === "session");
      });
    }
    const albums = Array.isArray(st.albums) ? st.albums : [];
    if (dom.selectAlbum) {
      if (albums.length > 0) {
        dom.selectAlbum.classList.remove("hidden");
        dom.selectAlbum.innerHTML = "";
        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = "Albums…";
        dom.selectAlbum.appendChild(placeholder);
        for (const a of albums) {
          const opt = document.createElement("option");
          opt.value = String(a.id);
          const count = Number(a.count ?? a.item_count ?? 0);
          const prefix = a.kind === "smart" ? "⚡ " : "";
          opt.textContent = `${prefix}${a.name} (${count})`;
          dom.selectAlbum.appendChild(opt);
        }
        if (state.scope === "album" && state.albumId) {
          dom.selectAlbum.value = String(state.albumId);
        }
      } else {
        dom.selectAlbum.classList.add("hidden");
      }
    }
  }

  let _loadSeq = 0;

  async function loadPhotos(append) {
    if (append && state.loading) return;
    const seq = ++_loadSeq;
    state.loading = true;
    try {
      const offset = append ? state.items.length : 0;
      const params = new URLSearchParams({
        scope: state.scope,
        limit: String(state.limit),
        offset: String(offset),
      });
      if (state.scope === "album" && state.albumId) {
        params.set("album_id", String(state.albumId));
      }
      const q = state.searchQuery.trim();
      if (q) {
        params.set("q", q);
      }
      if (state.ratingMin >= 1 && state.ratingMin <= 5) {
        params.set("rating_min", String(state.ratingMin));
      }
      if (state.colorLabel) {
        params.set("xmp_label", state.colorLabel);
      }

      const data = await mobileFetch(`/mobile/api/photos?${params.toString()}`);
      if (seq !== _loadSeq) return;
      const newItems = Array.isArray(data.items) ? data.items : [];
      if (append) {
        const seen = new Set(state.items.map((it) => String(it?.path || "")));
        const uniqueNew = newItems.filter((it) => it?.path && !seen.has(String(it.path)));
        state.items = state.items.concat(uniqueNew);
      } else {
        state.items = newItems;
      }
      state.total = Number(data.total ?? state.items.length);
      state.hasMore = Boolean(data.hasMore ?? data.has_more);
      renderGrid(append);
    } finally {
      if (seq === _loadSeq) {
        state.loading = false;
      }
    }
  }

  // =========================================================================
  // Loupe Zoom / Pan / Double-Tap 2.5x Focus Check
  // =========================================================================
  function clampPanBounds(scale, tx, ty) {
    if (scale <= 1.02) {
      return { tx: 0, ty: 0 };
    }
    const rect = dom.loupeStage ? dom.loupeStage.getBoundingClientRect() : { width: 360, height: 480 };
    const maxX = Math.max(0, rect.width * (scale - 1) * 0.55);
    const maxY = Math.max(0, rect.height * (scale - 1) * 0.55);
    return {
      tx: Math.max(-maxX, Math.min(maxX, tx)),
      ty: Math.max(-maxY, Math.min(maxY, ty)),
    };
  }

  function applyLoupeTransform(isGesturing) {
    if (!dom.loupeImg) return;
    dom.loupeImg.classList.toggle("is-gesturing", Boolean(isGesturing));
    if (zoom.scale <= 1.02 && zoom.tx === 0 && zoom.ty === 0) {
      dom.loupeImg.style.transform = "";
    } else {
      dom.loupeImg.style.transform = `translate3d(${zoom.tx.toFixed(1)}px, ${zoom.ty.toFixed(1)}px, 0) scale(${zoom.scale.toFixed(3)})`;
    }
    if (dom.loupeZoomPill) {
      const zoomed = zoom.scale > 1.02;
      dom.loupeZoomPill.classList.toggle("hidden", !zoomed);
      if (zoomed) {
        dom.loupeZoomPill.textContent = `${zoom.scale.toFixed(1)}× · Reset`;
      }
    }
  }

  function resetLoupeZoom() {
    zoom.scale = 1;
    zoom.tx = 0;
    zoom.ty = 0;
    applyLoupeTransform(false);
  }

  function toggleDoubleTapZoom(clientX, clientY) {
    if (zoom.scale > 1.05) {
      resetLoupeZoom();
      return;
    }
    const rect = dom.loupeStage.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    const px = clientX - cx;
    const py = clientY - cy;
    const targetScale = 2.5;
    const rawTx = px - px * targetScale;
    const rawTy = py - py * targetScale;
    const clamped = clampPanBounds(targetScale, rawTx, rawTy);
    zoom.scale = targetScale;
    zoom.tx = clamped.tx;
    zoom.ty = clamped.ty;
    applyLoupeTransform(false);
  }

  function openLoupe(index) {
    if (index < 0 || index >= state.items.length) return;
    state.loupeIndex = index;
    resetLoupeZoom();
    document.documentElement.classList.add("loupe-open");
    document.body.classList.add("loupe-open");
    dom.loupe.classList.remove("hidden");
    renderLoupe();
  }

  function closeLoupe() {
    const lastIdx = state.loupeIndex;
    resetLoupeZoom();
    state.loupeIndex = -1;
    document.documentElement.classList.remove("loupe-open");
    document.body.classList.remove("loupe-open");
    dom.loupe.classList.add("hidden");
    if (lastIdx >= 0 && dom.grid) {
      const tile = dom.grid.querySelector(`.m-tile[data-index="${lastIdx}"]`);
      if (tile && typeof tile.scrollIntoView === "function") {
        tile.scrollIntoView({ block: "nearest", behavior: "auto" });
      }
    }
  }

  function stepLoupe(delta) {
    if (state.loupeIndex < 0) return;
    const nextIdx = state.loupeIndex + delta;
    if (nextIdx < 0 || nextIdx >= state.items.length) return;
    state.loupeIndex = nextIdx;
    resetLoupeZoom();
    renderLoupe();
  }

  function renderLoupe() {
    const item = state.items[state.loupeIndex];
    if (!item) return;
    const p = itemPath(item);
    applyLoupeTransform(false);
    dom.loupeImg.src = previewUrl(p, 1400);
    dom.loupeImg.alt = item.filename || "Photo";
    dom.btnLoupeDownload.href = downloadUrl(p);
    dom.btnLoupeDownload.setAttribute("download", item.filename || "photo.jpg");

    const parts = [
      `${state.loupeIndex + 1}/${state.items.length}`,
      item.filename || "",
    ];
    if (item.camera_model) parts.push(item.camera_model);
    dom.loupeMeta.textContent = parts.filter(Boolean).join(" · ");

    const mark = normalizeMark(item.survey_mark);
    dom.btnWinner.classList.toggle("active", mark === "winner");
    dom.btnReject.classList.toggle("active", mark === "reject");

    const rating = Number(item.xmp_rating || 0);
    dom.starsRow.querySelectorAll(".m-star-btn").forEach((btn) => {
      const val = Number(btn.getAttribute("data-rating") || 0);
      btn.classList.toggle("active", val > 0 && val <= rating);
    });

    const activeColor = normalizeColorLabel(item.xmp_label);
    if (dom.colorRow) {
      dom.colorRow.querySelectorAll(".m-color-btn").forEach((btn) => {
        const c = btn.getAttribute("data-color") || "";
        const isAct = Boolean(activeColor && c === activeColor);
        btn.classList.toggle("active", isAct);
        btn.setAttribute("aria-pressed", isAct ? "true" : "false");
      });
    }

    updateUndoButton();

    // Bounded 3-slot preload ring (n+1, n+2, n-1) for instant couch swiping
    if (!state._preloadedUrls) state._preloadedUrls = new Set();
    for (const offset of [1, 2, -1]) {
      const neighbor = state.items[state.loupeIndex + offset];
      if (!neighbor) continue;
      const url = previewUrl(itemPath(neighbor), 1400);
      if (state._preloadedUrls.has(url)) continue;
      if (state._preloadedUrls.size >= 24) {
        const firstKey = state._preloadedUrls.values().next().value;
        if (firstKey) state._preloadedUrls.delete(firstKey);
      }
      state._preloadedUrls.add(url);
      const pre = new Image();
      pre.src = url;
    }

    // Auto-fetch next page while swiping near end of loaded items in Loupe
    if (
      state.hasMore &&
      !state.loading &&
      state.loupeIndex >= state.items.length - 4
    ) {
      loadPhotos(true).catch(() => {});
    }
  }

  // =========================================================================
  // Culling Actions: Mark, Rate, Color Label & 1-Tap Undo
  // =========================================================================
  async function markCurrent(desiredMark, advance) {
    const idx = state.loupeIndex;
    const item = state.items[idx];
    if (!item) return;
    const p = itemPath(item);
    const prevMark = normalizeMark(item.survey_mark);
    const prevRating = Number(item.xmp_rating || 0);
    const prevLabel = normalizeColorLabel(item.xmp_label);

    let nextMark;
    if (desiredMark === "clear") {
      nextMark = "clear";
    } else if (!advance && prevMark === desiredMark) {
      nextMark = "clear";
    } else {
      nextMark = desiredMark;
    }

    try {
      const res = await mobileFetch("/mobile/api/mark", {
        method: "POST",
        body: { path: p, mark: nextMark },
      });
      pushUndoEntry({
        kind: "mark",
        path: p,
        index: idx,
        prevMark,
        prevRating,
        prevLabel,
      });
      item.survey_mark = normalizeMark(res.survey_mark ?? res.mark ?? (nextMark === "clear" ? "" : nextMark));
      refreshCardAt(idx);
      if (item.survey_mark === "winner") showToast("★ Marked as Winner");
      else if (item.survey_mark === "reject") showToast("✕ Marked as Reject");
      else showToast("Mark cleared");

      if (advance && idx + 1 < state.items.length) {
        state.loupeIndex = idx + 1;
        resetLoupeZoom();
      }
      renderLoupe();
      loadStatus().catch(() => {});
    } catch (err) {
      showToast(`Mark failed: ${err.message}`);
    }
  }

  async function rateCurrent(rating) {
    const idx = state.loupeIndex;
    const item = state.items[idx];
    if (!item) return;
    const p = itemPath(item);
    const prevMark = normalizeMark(item.survey_mark);
    const prevRating = Number(item.xmp_rating || 0);
    const prevLabel = normalizeColorLabel(item.xmp_label);
    const nextRating = rating === 0 ? 0 : (prevRating === rating ? 0 : rating);

    try {
      const res = await mobileFetch("/mobile/api/rate", {
        method: "POST",
        body: { path: p, rating: nextRating },
      });
      pushUndoEntry({
        kind: "rate",
        path: p,
        index: idx,
        prevMark,
        prevRating,
        prevLabel,
      });
      const savedRating = res.rating !== undefined ? res.rating : (res.xmp_rating !== undefined ? res.xmp_rating : nextRating);
      item.xmp_rating = Number(savedRating || 0);
      refreshCardAt(idx);
      renderLoupe();
      showToast(item.xmp_rating > 0 ? `Saved ${item.xmp_rating}★ to .xmp` : "Rating cleared (.xmp)");
    } catch (err) {
      showToast(`Rating failed: ${err.message}`);
    }
  }

  async function colorCurrent(color) {
    const idx = state.loupeIndex;
    const item = state.items[idx];
    if (!item) return;
    const p = itemPath(item);
    const prevMark = normalizeMark(item.survey_mark);
    const prevRating = Number(item.xmp_rating || 0);
    const prevLabel = normalizeColorLabel(item.xmp_label);
    const cleanDesired = normalizeColorLabel(color);
    const nextLabel = (!cleanDesired || prevLabel === cleanDesired) ? "" : cleanDesired;

    try {
      const res = await mobileFetch("/mobile/api/rate", {
        method: "POST",
        body: { path: p, label: nextLabel },
      });
      pushUndoEntry({
        kind: "color",
        path: p,
        index: idx,
        prevMark,
        prevRating,
        prevLabel,
      });
      const savedLabel = typeof res.label === "string"
        ? normalizeColorLabel(res.label)
        : (typeof res.xmp_label === "string" ? normalizeColorLabel(res.xmp_label) : nextLabel);
      item.xmp_label = savedLabel;
      refreshCardAt(idx);
      renderLoupe();
      showToast(savedLabel ? `Saved ${savedLabel} label to .xmp` : "Color label cleared (.xmp)");
    } catch (err) {
      showToast(`Color label failed: ${err.message}`);
    }
  }

  async function undoLastAction() {
    if (state.undoBusy || state.undoStack.length === 0) return;
    const entry = state.undoStack.pop();
    state.undoBusy = true;
    updateUndoButton();

    try {
      if (entry.kind === "mark") {
        const restoreMark = entry.prevMark === "winner" ? "winner" : (entry.prevMark === "reject" ? "reject" : "clear");
        await mobileFetch("/mobile/api/mark", {
          method: "POST",
          body: { path: entry.path, mark: restoreMark },
        });
      } else if (entry.kind === "rate") {
        await mobileFetch("/mobile/api/rate", {
          method: "POST",
          body: { path: entry.path, rating: Number(entry.prevRating || 0) },
        });
      } else if (entry.kind === "color") {
        await mobileFetch("/mobile/api/rate", {
          method: "POST",
          body: { path: entry.path, label: String(entry.prevLabel || "") },
        });
      }

      let targetIdx = -1;
      if (entry.index >= 0 && entry.index < state.items.length && itemPath(state.items[entry.index]) === entry.path) {
        targetIdx = entry.index;
      } else {
        targetIdx = state.items.findIndex((it) => itemPath(it) === entry.path);
      }

      if (targetIdx >= 0) {
        const targetItem = state.items[targetIdx];
        if (entry.kind === "mark") targetItem.survey_mark = entry.prevMark;
        else if (entry.kind === "rate") targetItem.xmp_rating = entry.prevRating;
        else if (entry.kind === "color") targetItem.xmp_label = entry.prevLabel;
        refreshCardAt(targetIdx);

        if (state.loupeIndex >= 0) {
          if (state.loupeIndex !== targetIdx) {
            state.loupeIndex = targetIdx;
            resetLoupeZoom();
          }
          renderLoupe();
        }
      }

      if (entry.kind === "mark") {
        loadStatus().catch(() => {});
      }
      showToast("Undone");
    } catch (err) {
      state.undoStack.push(entry);
      showToast(`Undo failed: ${err.message}`);
    } finally {
      state.undoBusy = false;
      updateUndoButton();
    }
  }

  async function triggerZipDownload(payload, filename) {
    showToast("Preparing ZIP download…");
    try {
      const res = await fetch("/mobile/api/download-zip", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (res.status === 401) {
        showUnpaired("Session expired.");
        return;
      }
      if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try {
          const j = await res.json();
          if (j && j.detail) detail = String(j.detail);
        } catch (_e) {
          // ignore
        }
        throw new Error(detail);
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename || "GlassBoxPhoto_Photos.zip";
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 10000);
      showToast("ZIP download started.");
    } catch (err) {
      showToast(`ZIP failed: ${err.message}`);
    }
  }

  // =========================================================================
  // Touch Gestures on Loupe Stage: Swipe, Pinch-to-Zoom, Pan & Double-Tap
  // =========================================================================
  let touchMode = "none"; // "swipe" | "pan" | "pinch" | "none"
  let touchStartX = 0;
  let touchStartY = 0;
  let touchLastX = 0;
  let touchLastY = 0;
  let touchDeltaX = 0;
  let touchMaxMoved = 0;
  let touchStartTime = 0;
  let hadMultiTouch = false;

  let panOrigTx = 0;
  let panOrigTy = 0;

  let pinchStartDist = 0;
  let pinchStartMidX = 0;
  let pinchStartMidY = 0;
  let pinchStartScale = 1;
  let pinchStartTx = 0;
  let pinchStartTy = 0;

  let lastTapTime = 0;
  let lastTapX = 0;
  let lastTapY = 0;

  dom.loupeStage.addEventListener("touchstart", (e) => {
    if (e.target && typeof e.target.closest === "function" && e.target.closest("button")) {
      return;
    }
    if (!e.touches || e.touches.length === 0) return;

    if (e.touches.length >= 2) {
      hadMultiTouch = true;
      lastTapTime = 0;
      touchMode = "pinch";
      touchDeltaX = 0;
      dom.swipeWin.classList.add("hidden");
      dom.swipeRej.classList.add("hidden");
      const t0 = e.touches[0];
      const t1 = e.touches[1];
      pinchStartDist = Math.max(12, Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY));
      pinchStartMidX = (t0.clientX + t1.clientX) / 2;
      pinchStartMidY = (t0.clientY + t1.clientY) / 2;
      pinchStartScale = zoom.scale;
      pinchStartTx = zoom.tx;
      pinchStartTy = zoom.ty;
      return;
    }

    // Single finger start
    const t = e.touches[0];
    hadMultiTouch = false;
    touchStartX = t.clientX;
    touchStartY = t.clientY;
    touchLastX = t.clientX;
    touchLastY = t.clientY;
    touchDeltaX = 0;
    touchMaxMoved = 0;
    touchStartTime = Date.now();

    if (zoom.scale > 1.05) {
      touchMode = "pan";
      panOrigTx = zoom.tx;
      panOrigTy = zoom.ty;
    } else {
      touchMode = "swipe";
    }
  }, { passive: true });

  dom.loupeStage.addEventListener("touchmove", (e) => {
    if (touchMode === "none" || !e.touches) return;

    if (touchMode === "pinch" && e.touches.length >= 2) {
      e.preventDefault();
      const t0 = e.touches[0];
      const t1 = e.touches[1];
      const dist = Math.max(12, Math.hypot(t1.clientX - t0.clientX, t1.clientY - t0.clientY));
      const midX = (t0.clientX + t1.clientX) / 2;
      const midY = (t0.clientY + t1.clientY) / 2;
      const nextScale = Math.max(1.0, Math.min(4.0, pinchStartScale * (dist / pinchStartDist)));

      const rect = dom.loupeStage.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const p0x = pinchStartMidX - cx;
      const p0y = pinchStartMidY - cy;
      const p1x = midX - cx;
      const p1y = midY - cy;

      const rawTx = p1x - ((p0x - pinchStartTx) / pinchStartScale) * nextScale;
      const rawTy = p1y - ((p0y - pinchStartTy) / pinchStartScale) * nextScale;
      const clamped = clampPanBounds(nextScale, rawTx, rawTy);
      zoom.scale = nextScale;
      zoom.tx = clamped.tx;
      zoom.ty = clamped.ty;
      applyLoupeTransform(true);
      return;
    }

    if (e.touches.length !== 1) return;
    const t = e.touches[0];
    touchLastX = t.clientX;
    touchLastY = t.clientY;
    const dx = t.clientX - touchStartX;
    const dy = t.clientY - touchStartY;
    touchMaxMoved = Math.max(touchMaxMoved, Math.hypot(dx, dy));

    if (touchMode === "pan" || zoom.scale > 1.05) {
      // Suppress Winner/Reject swipe whenever zoomed
      e.preventDefault();
      dom.swipeWin.classList.add("hidden");
      dom.swipeRej.classList.add("hidden");
      const clamped = clampPanBounds(zoom.scale, panOrigTx + dx, panOrigTy + dy);
      zoom.tx = clamped.tx;
      zoom.ty = clamped.ty;
      applyLoupeTransform(true);
      return;
    }

    if (touchMode === "swipe") {
      if (Math.abs(dy) > Math.abs(dx) && Math.abs(dx) < 20) return;
      e.preventDefault();
      touchDeltaX = dx;
      dom.loupeImg.classList.add("is-gesturing");
      dom.loupeImg.style.transform = `translate3d(${Math.max(-140, Math.min(140, dx))}px, 0, 0)`;
      dom.swipeWin.classList.toggle("hidden", dx < 45);
      dom.swipeRej.classList.toggle("hidden", dx > -45);
    }
  }, { passive: false });

  function handleLoupeTouchEnd(e) {
    if (touchMode === "none") return;

    // Transition smoothly from 2-finger pinch to 1-finger pan if one finger remains on glass
    if (touchMode === "pinch" && e.touches && e.touches.length === 1) {
      if (zoom.scale > 1.05) {
        touchMode = "pan";
        touchStartX = e.touches[0].clientX;
        touchStartY = e.touches[0].clientY;
        panOrigTx = zoom.tx;
        panOrigTy = zoom.ty;
      } else {
        resetLoupeZoom();
        touchMode = "none";
      }
      return;
    }

    if (e.touches && e.touches.length > 0) return;

    const endedMode = touchMode;
    touchMode = "none";
    dom.swipeWin.classList.add("hidden");
    dom.swipeRej.classList.add("hidden");

    if (endedMode === "pinch") {
      if (zoom.scale < 1.05) {
        resetLoupeZoom();
      } else {
        applyLoupeTransform(false);
      }
      return;
    }

    // Check for single-finger double-tap (<280ms apart, <24px movement)
    const now = Date.now();
    const tapDuration = now - touchStartTime;
    if (!hadMultiTouch && touchMaxMoved < 24 && tapDuration < 300) {
      applyLoupeTransform(false);
      if (now - lastTapTime < 280 && Math.hypot(touchLastX - lastTapX, touchLastY - lastTapY) < 36) {
        lastTapTime = 0;
        toggleDoubleTapZoom(touchLastX, touchLastY);
        return;
      }
      lastTapTime = now;
      lastTapX = touchLastX;
      lastTapY = touchLastY;
      return;
    }

    if (endedMode === "pan" || zoom.scale > 1.05) {
      applyLoupeTransform(false);
      return;
    }

    // Unzoomed swipe release
    dom.loupeImg.classList.remove("is-gesturing");
    dom.loupeImg.style.transform = "";
    if (touchDeltaX > 65) {
      markCurrent("winner", true);
    } else if (touchDeltaX < -65) {
      markCurrent("reject", true);
    }
  }

  dom.loupeStage.addEventListener("touchend", handleLoupeTouchEnd);
  dom.loupeStage.addEventListener("touchcancel", handleLoupeTouchEnd);

  // Desktop / trackpad double-click support on Loupe stage
  dom.loupeStage.addEventListener("dblclick", (e) => {
    if (e.target && typeof e.target.closest === "function" && e.target.closest("button")) return;
    toggleDoubleTapZoom(e.clientX, e.clientY);
  });

  dom.loupeZoomPill?.addEventListener("click", (e) => {
    e.stopPropagation();
    resetLoupeZoom();
  });

  async function uploadFilesToPc(fileList) {
    const files = Array.from(fileList || []);
    if (files.length === 0) return;
    dom.uploadBar.classList.remove("hidden");
    let imported = 0;
    let skipped = 0;
    let failed = 0;

    for (let i = 0; i < files.length; i += 1) {
      const f = files[i];
      const pct = Math.round(((i + 0.2) / files.length) * 100);
      dom.uploadBarText.textContent = `Uploading ${i + 1}/${files.length}: ${f.name}`;
      dom.uploadProgressFill.style.width = `${pct}%`;
      try {
        const res = await fetch(`/mobile/api/upload?filename=${encodeURIComponent(f.name)}`, {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/octet-stream" },
          body: f,
        });
        if (res.status === 401) {
          showUnpaired("Session expired.");
          return;
        }
        const data = await res.json();
        if (!res.ok) {
          failed += 1;
        } else if (data.status === "duplicate_skipped") {
          skipped += 1;
        } else {
          imported += 1;
        }
      } catch (_err) {
        failed += 1;
      }
      dom.uploadProgressFill.style.width = `${Math.round(((i + 1) / files.length) * 100)}%`;
    }

    window.setTimeout(() => {
      dom.uploadBar.classList.add("hidden");
      dom.uploadProgressFill.style.width = "0%";
    }, 1200);

    const parts = [];
    if (imported > 0) parts.push(`${imported} imported`);
    if (skipped > 0) parts.push(`${skipped} duplicate${skipped === 1 ? "" : "s"} skipped`);
    if (failed > 0) parts.push(`${failed} failed`);
    showToast(parts.join(" · ") || "Upload complete");
    if (imported > 0) {
      loadStatus().catch(() => {});
      loadPhotos(false).catch(() => {});
    }
  }

  // =========================================================================
  // UI Event Bindings & Filter Bar 2.0
  // =========================================================================
  dom.btnUpload?.addEventListener("click", () => {
    dom.inputUpload?.click();
  });

  dom.inputUpload?.addEventListener("change", () => {
    if (dom.inputUpload.files && dom.inputUpload.files.length > 0) {
      uploadFilesToPc(dom.inputUpload.files).finally(() => {
        dom.inputUpload.value = "";
      });
    }
  });

  dom.filters.addEventListener("click", (e) => {
    const chip = e.target.closest("[data-scope]");
    if (!chip) return;
    state.scope = chip.getAttribute("data-scope") || "all";
    state.albumId = null;
    if (dom.selectAlbum) dom.selectAlbum.value = "";
    dom.filters.querySelectorAll(".m-chip").forEach((c) => c.classList.toggle("active", c === chip));
    loadPhotos(false).catch(() => {});
  });

  dom.selectAlbum.addEventListener("change", () => {
    const val = Number(dom.selectAlbum.value || 0);
    if (val > 0) {
      state.scope = "album";
      state.albumId = val;
      dom.filters.querySelectorAll(".m-chip").forEach((c) => c.classList.remove("active"));
      loadPhotos(false).catch(() => {});
    } else if (state.scope === "album") {
      state.scope = "all";
      state.albumId = null;
      dom.filters.querySelectorAll(".m-chip").forEach((c) => {
        c.classList.toggle("active", c.getAttribute("data-scope") === "all");
      });
      loadPhotos(false).catch(() => {});
    }
  });

  function syncSearchClearButton() {
    if (!dom.btnSearchClear || !dom.inputSearch) return;
    dom.btnSearchClear.classList.toggle("hidden", dom.inputSearch.value.length === 0);
  }

  function triggerSearchNow() {
    if (state.searchDebounceTimer) {
      window.clearTimeout(state.searchDebounceTimer);
      state.searchDebounceTimer = null;
    }
    const nextQ = dom.inputSearch ? dom.inputSearch.value : "";
    state.searchQuery = nextQ;
    syncSearchClearButton();
    loadPhotos(false).catch(() => {});
  }

  dom.inputSearch?.addEventListener("input", () => {
    syncSearchClearButton();
    if (state.searchDebounceTimer) window.clearTimeout(state.searchDebounceTimer);
    state.searchDebounceTimer = window.setTimeout(() => {
      state.searchDebounceTimer = null;
      state.searchQuery = dom.inputSearch ? dom.inputSearch.value : "";
      loadPhotos(false).catch(() => {});
    }, 260);
  });

  dom.inputSearch?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      dom.inputSearch.blur();
      triggerSearchNow();
    }
  });

  dom.btnSearchClear?.addEventListener("click", () => {
    if (!dom.inputSearch) return;
    dom.inputSearch.value = "";
    triggerSearchNow();
  });

  dom.selectRating?.addEventListener("change", () => {
    const val = Number(dom.selectRating.value || 0);
    state.ratingMin = val >= 1 && val <= 5 ? val : 0;
    loadPhotos(false).catch(() => {});
  });

  dom.selectColor?.addEventListener("change", () => {
    state.colorLabel = normalizeColorLabel(dom.selectColor.value || "");
    loadPhotos(false).catch(() => {});
  });

  dom.btnSelectMode.addEventListener("click", () => {
    state.selectMode = !state.selectMode;
    if (!state.selectMode) state.selectedPaths.clear();
    updateSelectBar();
    renderGrid(false);
  });

  dom.btnSelectCancel.addEventListener("click", () => {
    state.selectMode = false;
    state.selectedPaths.clear();
    updateSelectBar();
    renderGrid(false);
  });

  dom.btnZipSelected.addEventListener("click", () => {
    const paths = Array.from(state.selectedPaths);
    if (paths.length === 0) return;
    triggerZipDownload({ paths }, "GlassBoxPhoto_Selected.zip");
  });

  dom.btnDownloadZip.addEventListener("click", () => {
    if (state.selectedPaths.size > 0) {
      triggerZipDownload({ paths: Array.from(state.selectedPaths) }, "GlassBoxPhoto_Selected.zip");
    } else if (state.scope === "album" && state.albumId) {
      triggerZipDownload({ scope: "album", album_id: state.albumId }, "GlassBoxPhoto_Album.zip");
    } else if (state.scope === "session") {
      triggerZipDownload({ scope: "session" }, "GlassBoxPhoto_Session.zip");
    } else {
      triggerZipDownload({ scope: "winners" }, "GlassBoxPhoto_Winners.zip");
    }
  });

  dom.grid.addEventListener("click", (e) => {
    const card = e.target.closest(".m-card");
    if (!card) return;
    const idx = Number(card.dataset.index);
    const path = card.dataset.path;
    if (state.selectMode) {
      if (state.selectedPaths.has(path)) state.selectedPaths.delete(path);
      else state.selectedPaths.add(path);
      updateSelectBar();
      refreshCardAt(idx);
    } else {
      openLoupe(idx);
    }
  });

  dom.btnLoadMore.addEventListener("click", () => loadPhotos(true).catch(() => {}));

  let loadingMore = false;
  window.addEventListener("scroll", () => {
    if (loadingMore || !state.hasMore || state.loupeIndex >= 0) return;
    const nearBottom = (window.innerHeight + window.scrollY) >= (document.documentElement.scrollHeight - 480);
    if (nearBottom) {
      loadingMore = true;
      loadPhotos(true)
        .catch(() => {})
        .finally(() => {
          loadingMore = false;
        });
    }
  }, { passive: true });

  dom.btnLoupeClose.addEventListener("click", () => closeLoupe());
  dom.btnUndo?.addEventListener("click", () => undoLastAction());
  dom.btnWinner.addEventListener("click", () => markCurrent("winner", false));
  dom.btnReject.addEventListener("click", () => markCurrent("reject", false));
  dom.btnPrev.addEventListener("click", () => stepLoupe(-1));
  dom.btnNext.addEventListener("click", () => stepLoupe(1));

  dom.starsRow.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rating]");
    if (!btn) return;
    const val = Number(btn.getAttribute("data-rating") || 0);
    if (val >= 1 && val <= 5) rateCurrent(val);
  });

  dom.colorRow?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-color]");
    if (!btn) return;
    const col = btn.getAttribute("data-color") || "";
    if (col) colorCurrent(col);
  });

  // =========================================================================
  // Tablet / iPad Hardware Keyboard Shortcuts
  // =========================================================================
  window.addEventListener("keydown", (e) => {
    const tgt = e.target;
    if (tgt && (tgt.tagName === "INPUT" || tgt.tagName === "TEXTAREA" || tgt.tagName === "SELECT" || tgt.isContentEditable)) {
      return;
    }
    if (state.loupeIndex < 0) return;

    if (e.key === "Escape") {
      e.preventDefault();
      if (zoom.scale > 1.05) {
        resetLoupeZoom();
      } else {
        closeLoupe();
      }
      return;
    }

    if ((e.key === "z" || e.key === "Z") && !e.altKey && !e.shiftKey) {
      e.preventDefault();
      undoLastAction();
      return;
    }

    if (e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "ArrowLeft") {
      e.preventDefault();
      stepLoupe(-1);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      stepLoupe(1);
    } else if (e.key === "p" || e.key === "P") {
      e.preventDefault();
      markCurrent("winner", true);
    } else if (e.key === "x" || e.key === "X") {
      e.preventDefault();
      markCurrent("reject", true);
    } else if (e.key === "u" || e.key === "U") {
      e.preventDefault();
      markCurrent("clear", false);
    } else if (e.key >= "0" && e.key <= "5") {
      e.preventDefault();
      rateCurrent(Number(e.key));
    } else if (KEY_TO_COLOR[e.key]) {
      e.preventDefault();
      colorCurrent(KEY_TO_COLOR[e.key]);
    }
  });

  // =========================================================================
  // Couch-Culling Infinite Scroll & Standby/Wi-Fi Reconnect Resilience
  // =========================================================================
  if (typeof IntersectionObserver !== "undefined" && dom.loadMoreWrap) {
    const infiniteObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting && state.hasMore && !state.loading) {
            loadPhotos(true).catch(() => {});
            break;
          }
        }
      },
      { rootMargin: "320px 0px" }
    );
    infiniteObserver.observe(dom.loadMoreWrap);
  }

  let _lastWakeCheckAt = 0;
  function checkConnectionOnWake() {
    if (document.visibilityState === "hidden") return;
    const now = Date.now();
    if (now - _lastWakeCheckAt < 3000) return;
    _lastWakeCheckAt = now;
    loadStatus().catch(() => {
      showToast("Connection to PC interrupted — tap Load More or reload when Wi-Fi returns.", "error");
    });
  }
  document.addEventListener("visibilitychange", checkConnectionOnWake);
  window.addEventListener("online", checkConnectionOnWake);

  // Boot
  (async function boot() {
    try {
      await loadStatus();
      await loadPhotos(false);
    } catch (_err) {
      // Unpaired state already displayed on 401
    }
  })();
})();
