/**
 * GlassBox Photo — Touch-First Mobile Companion App
 * Strict CSP compliant: zero inline handlers, zero native dialogs.
 */
(function () {
  "use strict";

  const state = {
    scope: "all",
    albumId: null,
    items: [],
    total: 0,
    offset: 0,
    limit: 60,
    hasMore: false,
    selectMode: false,
    selectedPaths: new Set(),
    loupeIndex: -1,
    toastTimer: null,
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
    selectAlbum: document.getElementById("select-m-album"),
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
    btnLoupeDownload: document.getElementById("btn-m-loupe-download"),
    loupeStage: document.getElementById("m-loupe-stage"),
    loupeImg: document.getElementById("m-loupe-img"),
    swipeWin: document.getElementById("m-swipe-win"),
    swipeRej: document.getElementById("m-swipe-rej"),
    starsRow: document.getElementById("m-stars-row"),
    btnPrev: document.getElementById("btn-m-prev"),
    btnReject: document.getElementById("btn-m-reject"),
    btnWinner: document.getElementById("btn-m-winner"),
    btnNext: document.getElementById("btn-m-next"),
    toast: document.getElementById("m-toast"),
  };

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
      const card = document.createElement("div");
      card.className = "m-card";
      card.dataset.index = String(i);
      card.dataset.path = item.canonical_path;
      applyCardState(card, item);

      const img = document.createElement("img");
      img.loading = "lazy";
      img.decoding = "async";
      img.src = previewUrl(item.canonical_path, 480);
      img.alt = item.filename || "Photo";
      card.appendChild(img);

      const badges = document.createElement("div");
      badges.className = "m-card-badges";
      card.appendChild(badges);
      renderCardBadges(badges, item);

      if (state.selectMode) {
        const chk = document.createElement("div");
        chk.className = "m-select-check";
        chk.textContent = state.selectedPaths.has(item.canonical_path) ? "✓" : "";
        card.appendChild(chk);
      }

      frag.appendChild(card);
    }
    dom.grid.appendChild(frag);
  }

  function applyCardState(card, item) {
    card.classList.toggle("is-winner", item.survey_mark === "winner");
    card.classList.toggle("is-reject", item.survey_mark === "reject");
    card.classList.toggle("is-selected", state.selectedPaths.has(item.canonical_path));
  }

  function renderCardBadges(container, item) {
    container.innerHTML = "";
    if (item.survey_mark === "winner") {
      const b = document.createElement("span");
      b.className = "m-badge m-badge-win";
      b.textContent = "★";
      container.appendChild(b);
    } else if (item.survey_mark === "reject") {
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
    applyCardState(card, item);
    const badges = card.querySelector(".m-card-badges");
    if (badges) renderCardBadges(badges, item);
    const chk = card.querySelector(".m-select-check");
    if (chk) chk.textContent = state.selectedPaths.has(item.canonical_path) ? "✓" : "";
  }

  async function loadStatus() {
    const st = await mobileFetch("/mobile/api/status");
    const libTotal = Number(st.library_total || 0);
    const sessCount = Number(st.session_count || 0);
    if (dom.countPill) {
      dom.countPill.textContent = sessCount > 0 && libTotal === 0
        ? `Session: ${sessCount.toLocaleString()} · ★${st.winners_count}`
        : `${libTotal.toLocaleString()} · ★${st.winners_count}`;
    }
    if (dom.chipSession) {
      dom.chipSession.classList.toggle("hidden", sessCount <= 0);
      dom.chipSession.textContent = sessCount > 0 ? `Session (${sessCount})` : "Session";
    }
    if (libTotal === 0 && sessCount > 0 && state.scope === "all") {
      state.scope = "session";
      dom.filters.querySelectorAll(".m-chip").forEach((c) => {
        c.classList.toggle("active", c.getAttribute("data-scope") === "session");
      });
    }
    const albums = Array.isArray(st.albums) ? st.albums : [];
    if (albums.length > 0 && dom.selectAlbum) {
      dom.selectAlbum.classList.remove("hidden");
      dom.selectAlbum.innerHTML = `<option value="">Albums…</option>`;
      for (const a of albums) {
        const opt = document.createElement("option");
        opt.value = String(a.id);
        opt.textContent = `${a.name} (${a.item_count})`;
        dom.selectAlbum.appendChild(opt);
      }
    }
  }

  async function loadPhotos(append) {
    const offset = append ? state.items.length : 0;
    const params = new URLSearchParams({
      scope: state.scope,
      limit: String(state.limit),
      offset: String(offset),
    });
    if (state.scope === "album" && state.albumId) {
      params.set("album_id", String(state.albumId));
    }
    const data = await mobileFetch(`/mobile/api/photos?${params.toString()}`);
    const newItems = Array.isArray(data.items) ? data.items : [];
    if (append) {
      state.items = state.items.concat(newItems);
    } else {
      state.items = newItems;
    }
    state.total = Number(data.total || state.items.length);
    state.hasMore = Boolean(data.hasMore ?? data.has_more);
    renderGrid(append);
  }

  function openLoupe(index) {
    if (index < 0 || index >= state.items.length) return;
    state.loupeIndex = index;
    document.body.classList.add("loupe-open");
    dom.loupe.classList.remove("hidden");
    renderLoupe();
  }

  function closeLoupe() {
    state.loupeIndex = -1;
    document.body.classList.remove("loupe-open");
    dom.loupe.classList.add("hidden");
  }

  function renderLoupe() {
    const item = state.items[state.loupeIndex];
    if (!item) return;
    dom.loupeImg.style.transform = "";
    dom.loupeImg.src = previewUrl(item.canonical_path, 1400);
    dom.loupeImg.alt = item.filename || "Photo";
    dom.btnLoupeDownload.href = downloadUrl(item.canonical_path);
    dom.btnLoupeDownload.setAttribute("download", item.filename || "photo.jpg");

    const parts = [
      `${state.loupeIndex + 1}/${state.items.length}`,
      item.filename || "",
    ];
    if (item.camera_model) parts.push(item.camera_model);
    dom.loupeMeta.textContent = parts.filter(Boolean).join(" · ");

    dom.btnWinner.classList.toggle("active", item.survey_mark === "winner");
    dom.btnReject.classList.toggle("active", item.survey_mark === "reject");

    const rating = Number(item.xmp_rating || 0);
    dom.starsRow.querySelectorAll(".m-star-btn").forEach((btn) => {
      const val = Number(btn.getAttribute("data-rating") || 0);
      btn.classList.toggle("active", val > 0 && val <= rating);
    });

    // Preload next photo for instant swiping
    const nextItem = state.items[state.loupeIndex + 1];
    if (nextItem) {
      const pre = new Image();
      pre.src = previewUrl(nextItem.canonical_path, 1400);
    }
  }

  async function toggleMark(desiredMark, advance) {
    const item = state.items[state.loupeIndex];
    if (!item) return;
    const nextMark = item.survey_mark === desiredMark ? "clear" : desiredMark;
    try {
      const res = await mobileFetch("/mobile/api/mark", {
        method: "POST",
        body: { path: item.canonical_path, mark: nextMark },
      });
      item.survey_mark = res.survey_mark || "";
      refreshCardAt(state.loupeIndex);
      renderLoupe();
      if (item.survey_mark === "winner") showToast("★ Marked as Winner");
      else if (item.survey_mark === "reject") showToast("✕ Marked as Reject");
      else showToast("Mark cleared");
      if (advance && state.loupeIndex + 1 < state.items.length) {
        state.loupeIndex += 1;
        renderLoupe();
      }
      loadStatus().catch(() => {});
    } catch (err) {
      showToast(`Mark failed: ${err.message}`);
    }
  }

  async function setRating(rating) {
    const item = state.items[state.loupeIndex];
    if (!item) return;
    const nextRating = Number(item.xmp_rating || 0) === rating ? 0 : rating;
    try {
      const res = await mobileFetch("/mobile/api/rate", {
        method: "POST",
        body: { path: item.canonical_path, rating: nextRating },
      });
      item.xmp_rating = res.xmp_rating;
      refreshCardAt(state.loupeIndex);
      renderLoupe();
      showToast(nextRating > 0 ? `Saved ${nextRating}★ to .xmp` : "Rating cleared (.xmp)");
    } catch (err) {
      showToast(`Rating failed: ${err.message}`);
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

  // Touch swipe handling inside loupe
  let touchStartX = 0;
  let touchStartY = 0;
  let touchDeltaX = 0;
  let touchTracking = false;

  dom.loupeStage.addEventListener("touchstart", (e) => {
    if (!e.touches || e.touches.length !== 1) return;
    touchStartX = e.touches[0].clientX;
    touchStartY = e.touches[0].clientY;
    touchDeltaX = 0;
    touchTracking = true;
  }, { passive: true });

  dom.loupeStage.addEventListener("touchmove", (e) => {
    if (!touchTracking || !e.touches || e.touches.length !== 1) return;
    const dx = e.touches[0].clientX - touchStartX;
    const dy = e.touches[0].clientY - touchStartY;
    if (Math.abs(dy) > Math.abs(dx) && Math.abs(dx) < 20) return;
    touchDeltaX = dx;
    dom.loupeImg.style.transform = `translateX(${Math.max(-140, Math.min(140, dx))}px)`;
    dom.swipeWin.classList.toggle("hidden", dx < 45);
    dom.swipeRej.classList.toggle("hidden", dx > -45);
  }, { passive: true });

  dom.loupeStage.addEventListener("touchend", () => {
    if (!touchTracking) return;
    touchTracking = false;
    dom.loupeImg.style.transform = "";
    dom.swipeWin.classList.add("hidden");
    dom.swipeRej.classList.add("hidden");
    if (touchDeltaX > 65) {
      toggleMark("winner", true);
    } else if (touchDeltaX < -65) {
      toggleMark("reject", true);
    }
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
  }

  // UI Event Bindings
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
    }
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
  dom.btnWinner.addEventListener("click", () => toggleMark("winner", false));
  dom.btnReject.addEventListener("click", () => toggleMark("reject", false));
  dom.btnPrev.addEventListener("click", () => {
    if (state.loupeIndex > 0) {
      state.loupeIndex -= 1;
      renderLoupe();
    }
  });
  dom.btnNext.addEventListener("click", () => {
    if (state.loupeIndex + 1 < state.items.length) {
      state.loupeIndex += 1;
      renderLoupe();
    }
  });
  dom.starsRow.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rating]");
    if (!btn) return;
    const val = Number(btn.getAttribute("data-rating") || 0);
    if (val >= 1 && val <= 5) setRating(val);
  });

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
