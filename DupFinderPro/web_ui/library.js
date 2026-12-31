/**
 * DupFinder Pro v9.3.0 — Persistent Library Mode UI (Visual Timeline + Offline World Map + Facets + Hybrid Search + Video Scenes)
 * Zero-Build Vanilla ES Module — Strict CSP compliant (zero inline event handlers, zero window.alert/confirm/prompt).
 */
import { WorldMapView } from "./map.js";
import { renderProHistogram, formatBytes, formatDate, resolveDevelopInfo } from "./compare.js";

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const VIRTUAL_GRID_THRESHOLD = 500;
const VIRTUAL_OVERSCAN_ROWS = 3;
const INTERNAL_TAG_TOKENS = new Set([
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
]);

function formatLeafTag(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const parts = s.split(/[|/]/).map((p) => p.trim()).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : s;
}

function isNoiseTag(raw) {
  const s = String(raw || "").trim().toLowerCase();
  if (!s) return true;
  if (INTERNAL_TAG_TOKENS.has(s)) return true;
  const leaf = formatLeafTag(s).toLowerCase();
  if (!leaf || INTERNAL_TAG_TOKENS.has(leaf)) return true;
  return false;
}

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getBasename(p) {
  const s = String(p || "").replace(/[\\/]+$/, "");
  const idx = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return idx >= 0 ? s.slice(idx + 1) : s;
}

function getParentDir(p) {
  const s = String(p || "").replace(/[\\/]+$/, "");
  const idx = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return idx > 0 ? s.slice(0, idx) : s;
}

function formatShortDate(item) {
  const raw = String(item?.captured_at || item?.taken_at || item?.exif_date || "").trim();
  if (raw && raw.length >= 10) return raw.slice(0, 10);
  const ts = Number(item?.mtime || 0);
  if (Number.isFinite(ts) && ts > 0) {
    const d = new Date(ts > 1e12 ? ts : ts * 1000);
    if (!Number.isNaN(d.getTime())) {
      return d.toISOString().slice(0, 10);
    }
  }
  return "";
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

function formatTimestampSec(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  const mins = Math.floor(s / 60);
  const rem = s % 60;
  return `${mins}:${String(rem).padStart(2, "0")}`;
}

function formatInspectorDevelop(item, exif = null) {
  const info = resolveDevelopInfo(item, exif);
  if (info.isEdited) {
    const srcPart = info.editSource ? ` (${info.editSource})` : "";
    const pickPart = info.isPick ? " · Pick" : "";
    return {
      text: `${info.label}${srcPart}${pickPart}`,
      title: info.editSource || info.label,
    };
  }
  return {
    text: info.isPick ? "Unedited · Pick" : "Unedited",
    title: "",
  };
}

export class LibraryView {
  constructor(options = {}) {
    this.onOpenSurvey = options.onOpenSurvey || null;
    this.onSendToSession = options.onSendToSession || null;
    this.onSendToCatalog = options.onSendToCatalog || null;
    this.onContextMenu = options.onContextMenu || null;
    this.onOpenVideo = options.onOpenVideo || null;
    this.onOpenReverseFace = options.onOpenReverseFace || null;
    this.onOpenAlbumModal = options.onOpenAlbumModal || null;
    this.onOpenPhotobook = options.onOpenPhotobook || null;
    this.onOpenGalleryExport = options.onOpenGalleryExport || null;
    this.onOpenVlmFilter = options.onOpenVlmFilter || null;
    this.onOpenHighlightsModal = options.onOpenHighlightsModal || null;
    this.onEditXmp = options.onEditXmp || null;
    this.onAutoTag = options.onAutoTag || null;
    this.onOpenAutoTag = options.onOpenAutoTag || null;
    this.onVlmCaption = options.onVlmCaption || null;
    this.onRunOcr = options.onRunOcr || null;
    this.onIdentifyFaces = options.onIdentifyFaces || null;
    this.onOpenFile = options.onOpenFile || null;
    this.onCopyPath = options.onCopyPath || null;
    this.onCopyToFolder = options.onCopyToFolder || null;
    this.onBatchRename = options.onBatchRename || null;
    this.onClearSurveyMarks = options.onClearSurveyMarks || null;
    this.onToggleWinner = options.onToggleWinner || null;
    this.onToggleLoser = options.onToggleLoser || null;
    this.onBatchSurveyOutcome = options.onBatchSurveyOutcome || null;
    this.onQuickXmpSynced = options.onQuickXmpSynced || null;
    this.onComparePair = options.onComparePair || null;
    this.onToggleEditedPreview = options.onToggleEditedPreview || null;
    this.onOpenSinglePreview = options.onOpenSinglePreview || null;
    this.showToast = options.showToast || (() => {});
    this.apiFetch = options.apiFetch || defaultApiFetch;

    this.el = {
      searchInput: document.getElementById("lib-search-input"),
      parsedChips: document.getElementById("lib-parsed-chips"),
      semanticToggle: document.getElementById("lib-semantic-toggle"),
      sensitivitySelect: document.getElementById("lib-sensitivity-select"),
      sortSelect: document.getElementById("lib-sort-select"),
      btnViewGrid: document.getElementById("btn-lib-view-grid"),
      btnViewMap: document.getElementById("btn-lib-view-map"),
      btnAddFolder: document.getElementById("btn-lib-add-folder"),
      btnSync: document.getElementById("btn-lib-sync"),
      btnAutoWatch: document.getElementById("btn-lib-auto-watch"),
      btnOcrScan: document.getElementById("btn-lib-ocr-scan"),
      btnVideoIndex: document.getElementById("btn-lib-video-index"),
      btnReverseFace: document.getElementById("btn-lib-reverse-face"),
      btnVlmCopilot: document.getElementById("btn-lib-vlm-copilot"),
      btnHighlights: document.getElementById("btn-lib-highlights"),
      btnStackSimilar: document.getElementById("btn-lib-stack-similar"),
      stackBar: document.getElementById("lib-stack-bar"),
      btnStackModeVisual: document.getElementById("btn-lib-stack-mode-visual"),
      btnStackModeBurst: document.getElementById("btn-lib-stack-mode-burst"),
      stackSensitivity: document.getElementById("lib-stack-sensitivity"),
      stackWindowWrap: document.getElementById("lib-stack-window-wrap"),
      stackWindow: document.getElementById("lib-stack-window"),
      chkStackOnly: document.getElementById("chk-lib-stack-only"),
      stackSummary: document.getElementById("lib-stack-summary"),
      btnAutoCullStacks: document.getElementById("btn-lib-auto-cull-stacks"),
      btnUndoAutoCull: document.getElementById("btn-lib-undo-auto-cull"),
      btnResetUnstacked: document.getElementById("btn-lib-reset-unstacked"),
      btnStackExpandAll: document.getElementById("btn-lib-stack-expand-all"),
      btnStackCollapseAll: document.getElementById("btn-lib-stack-collapse-all"),
      btnStackExit: document.getElementById("btn-lib-stack-exit"),
      btnSyncCancel: document.getElementById("btn-lib-sync-cancel"),
      btnSurvey: document.getElementById("btn-lib-survey"),
      btnCopyFolder: document.getElementById("btn-lib-copy-folder"),
      btnBatchRename: document.getElementById("btn-lib-batch-rename"),
      btnPhotobook: document.getElementById("btn-lib-photobook"),
      btnGalleryExport: document.getElementById("btn-lib-gallery-export"),
      btnSendSession: document.getElementById("btn-lib-send-session"),
      btnSendCatalog: document.getElementById("btn-lib-send-catalog"),
      btnEditedPreview: document.getElementById("btn-lib-edited-preview"),
      btnPairRawJpeg: document.getElementById("btn-lib-pair-raw-jpeg"),
      btnInspectorToggle: document.getElementById("btn-lib-inspector-toggle"),
      syncBar: document.getElementById("lib-sync-bar"),
      timelineWrap: document.getElementById("lib-timeline-wrap"),
      facetsSidebar: document.getElementById("lib-facets-sidebar"),
      grid: document.getElementById("lib-grid"),
      mapWrap: document.getElementById("lib-map-wrap"),
      statusBar: document.getElementById("lib-status-bar"),
      pagination: document.getElementById("lib-pagination"),
      floatingActionBar: document.getElementById("lib-floating-action-bar"),
      fabCount: document.getElementById("lib-fab-count"),
      btnFabWinner: document.getElementById("btn-lib-fab-winner"),
      btnFabReject: document.getElementById("btn-lib-fab-reject"),
      fabStars: document.getElementById("lib-fab-stars"),
      btnFabAutoTag: document.getElementById("btn-lib-fab-autotag"),
      btnFabCatalog: document.getElementById("btn-lib-fab-catalog"),
      btnFabRename: document.getElementById("btn-lib-fab-rename"),
      btnFabClear: document.getElementById("btn-lib-fab-clear"),
      inspectorResizer: document.getElementById("lib-inspector-resizer"),
      inspectorPanel: document.getElementById("lib-inspector-panel"),
    };

    this.roots = [];
    this.collections = [];
    this.stats = {};
    this.facets = null;
    this.timeline = { granularity: "month", buckets: [] };
    this.items = [];
    this.total = 0;
    this.tookMs = 0;
    this.semanticUsed = false;
    this.parsedSources = [];
    this.parsedSummary = "";
    this.highlightsMode = null;
    this.pairRawJpeg = false;
    this._pairedCount = 0;
    this.stackMode = false;
    this.stackConfig = {
      mode: "visual",
      stack_sensitivity: "balanced",
      time_window_sec: 300,
      only_stacks: false,
    };
    this.stackData = null;
    this.expandedStackIds = new Set();
    this._stackCoverOverride = new Map();
    this._excludedStackCount = 0;
    this._unstackedPaths = new Set();
    try {
      const savedUnstacked = JSON.parse(localStorage.getItem("glassbox_unstacked_paths") || "[]");
      if (Array.isArray(savedUnstacked)) {
        for (const p of savedUnstacked) {
          if (typeof p === "string" && p) this._unstackedPaths.add(p);
        }
      }
    } catch {
      // Ignore storage errors
    }
    this.selectedPaths = new Set();
    this._lastSelectedPath = null;
    this._lastStackCullSnapshot = null;
    this._rawPreviewHeld = false;
    this.winnerPaths = new Set();
    this.loserPaths = new Set();

    this.pageLimit = 60;
    this.showAllBatchSize = 200;
    this.showAllMode = localStorage.getItem("dupfinder_lib_show_all") === "1";
    this.loadingMore = false;
    this._queryEpoch = 0;
    this._gridDelegatedBound = false;
    this._delegatedGridEl = null;
    this._renderSeq = 0;
    this._renderRafId = null;
    this._pendingChunkCursor = 0;
    this._pendingChunkTargetLen = 0;
    this._patchTemplate = null;
    this._virtualGrid = {
      active: false,
      startIdx: 0,
      endIdx: 0,
      cols: 4,
      rowHeight: 256,
      rafId: 0,
      scrollEl: null,
      boundScroll: null,
      resizeObserver: null,
    };
    this._inspectorChannel =
      typeof BroadcastChannel !== "undefined" ? new BroadcastChannel("dupfinder-lib-inspector") : null;
    if (this._inspectorChannel) {
      this._inspectorChannel.addEventListener("message", (ev) => {
        const msg = ev?.data;
        if (msg && msg.type === "xmp_updated" && msg.path && msg.patch) {
          this.applyXmpPatch([msg.path], msg.patch);
          this.loadFacets();
        }
      });
    }

    this.filters = {
      q: "",
      semantic: false,
      sensitivity: "balanced",
      root_id: null,
      root_ids: [],
      year: null,
      month: null,
      camera: null,
      lens: null,
      place: null,
      person: null,
      tag: null,
      is_blink: false,
      any_smile: false,
      any_eye_contact: false,
      clutter_type: null,
      exposure_status: null,
      edited_only: false,
      lat_min: null,
      lat_max: null,
      lon_min: null,
      lon_max: null,
      region_label: null,
      media_type: null,
      collection_id: null,
      min_rating: null,
      xmp_label: null,
      survey_mark: null,
      catalog_status: null,
      include_offline: true,
      sort: "date_desc",
      limit: this.showAllMode ? this.showAllBatchSize : this.pageLimit,
      offset: 0,
    };

    this.viewMode = "grid";
    this.autoWatchEnabled = false;
    this._persistedAutoWatch = null;
    this._autoWatchSyncedOnce = false;
    this._autoWatchBusy = false;
    this.syncRunning = false;
    this.syncPollTimer = null;
    this.ocrRunning = false;
    this.ocrPollTimer = null;
    this.videoIndexRunning = false;
    this.videoIndexPollTimer = null;
    this.searchDebounceTimer = null;
    this.loadingQuery = false;
    this.catalogState = { connected: false, label: "Send to LR", title: "" };

    this.inspectorOpen = localStorage.getItem("dupfinder_lib_inspector") === "1";
    const savedInspWidth = Number(localStorage.getItem("dupfinder_lib_inspector_width"));
    this.inspectorWidth = Number.isFinite(savedInspWidth) && savedInspWidth >= 300
      ? Math.max(300, Math.min(1200, Math.round(savedInspWidth)))
      : 420;
    this.editedPreviewEnabled = true;
    this.previewRev = 0;
    this.focusedPath = null;
    this.inspectorShowHistogram = localStorage.getItem("dupfinder_lib_insp_hist") !== "0";
    this.inspectorShowPeaking = false;
    const savedInspTab = localStorage.getItem("dupfinder_lib_insp_tab") || "info";
    this.inspectorTab = ["info", "tags", "ai"].includes(savedInspTab) ? savedInspTab : "info";
    this._exifCache = new Map();
    this._inspectorRenderToken = 0;
    this.regionCenter = null;
    this.timeTravel = null;
    this.nextCursor = null;
    this.cursorStack = new Map([[0, null]]);
    this._lastCursorQueryKey = "";
    this._dirty = false;
    this._onKeyDownBound = (e) => this._onKeyDown(e);
    this._onKeyUpBound = (e) => this._onKeyUp(e);
    this._onWindowBlurBound = () => this.setInspectorRawPreviewHeld(false);

    this.mapView = new WorldMapView(this.el.mapWrap, {
      apiFetch: this.apiFetch,
      onSelectRegion: (region) => {
        if (!region) return;
        this.timeTravel = null;
        this.filters.lat_min = region.lat_min;
        this.filters.lat_max = region.lat_max;
        this.filters.lon_min = region.lon_min;
        this.filters.lon_max = region.lon_max;
        this.filters.region_label = region.label
          ? `${region.label} (${Number(region.count || 0).toLocaleString()})`
          : "Selected Region";
        this.regionCenter = Number.isFinite(Number(region.lat)) && Number.isFinite(Number(region.lon))
          ? { lat: Number(region.lat), lon: Number(region.lon), label: String(region.label || "Spot") }
          : null;
        this.filters.offset = 0;
        this.setViewMode("grid");
        this.renderFacets();
        this.queryItems();
      },
      onSpotTimeTravel: (spot) => {
        if (!spot) return;
        this.openLocationTimeTravel(spot.lat, spot.lon, spot.label || "Location");
      },
    });

    this._bindStaticEvents();
  }

  _bindStaticEvents() {
    this.el.searchInput?.addEventListener("input", () => {
      this.filters.q = this.el.searchInput.value;
      this.filters.offset = 0;
      this._renderParsedQueryChips();
      this._updateClearFiltersButton();
      clearTimeout(this.searchDebounceTimer);
      this.searchDebounceTimer = setTimeout(() => {
        this.queryItems();
      }, 250);
    });

    this.el.searchInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        clearTimeout(this.searchDebounceTimer);
        this.filters.q = this.el.searchInput.value;
        this.filters.offset = 0;
        this._renderParsedQueryChips();
        this.queryItems();
      }
    });

    this.el.semanticToggle?.addEventListener("change", () => {
      this.filters.semantic = Boolean(this.el.semanticToggle.checked);
      this.filters.offset = 0;
      this._renderParsedQueryChips();
      this._persistSetting({ library_ai_search: this.filters.semantic });
      this.queryItems();
    });

    this.el.sensitivitySelect?.addEventListener("change", () => {
      this.filters.sensitivity = this.el.sensitivitySelect.value || "balanced";
      this.filters.offset = 0;
      this.queryItems();
    });

    this.el.sortSelect?.addEventListener("change", () => {
      this.filters.sort = this.el.sortSelect.value || "date_desc";
      this.filters.offset = 0;
      this._persistSetting({ library_sort: this.filters.sort });
      this.queryItems();
    });

    this.el.btnViewGrid?.addEventListener("click", () => this.setViewMode("grid"));
    this.el.btnViewMap?.addEventListener("click", () => this.setViewMode("map"));
    this.el.btnAddFolder?.addEventListener("click", () => this.addRootFolder());
    this.el.btnSync?.addEventListener("click", () => this.startSync());
    this.el.btnAutoWatch?.addEventListener("click", () => this.toggleAutoWatch());
    this.el.btnOcrScan?.addEventListener("click", () => this.startOcrBatchScan());
    this.el.btnVideoIndex?.addEventListener("click", () => this.startVideoSceneIndex());
    this.el.btnReverseFace?.addEventListener("click", () => this.onOpenReverseFace?.());
    this.el.btnVlmCopilot?.addEventListener("click", () => this.openVlmFilterFromSelection());
    this.el.btnHighlights?.addEventListener("click", () => this.onOpenHighlightsModal?.());
    this.el.btnStackSimilar?.addEventListener("click", () => this.toggleStackMode());
    this.el.btnStackModeVisual?.addEventListener("click", () => this.setStackModeKind("visual"));
    this.el.btnStackModeBurst?.addEventListener("click", () => this.setStackModeKind("burst"));
    this.el.stackSensitivity?.addEventListener("change", () => {
      this.stackConfig.stack_sensitivity = String(this.el.stackSensitivity.value || "balanced");
      this._persistSetting({ library_stack_sensitivity: this.stackConfig.stack_sensitivity });
      if (this.stackMode) this.queryStacks();
    });
    this.el.stackWindow?.addEventListener("change", () => {
      this.stackConfig.time_window_sec = Math.max(5, Number(this.el.stackWindow.value || 300));
      this._persistSetting({ library_stack_window: this.stackConfig.time_window_sec });
      if (this.stackMode) this.queryStacks();
    });
    this.el.chkStackOnly?.addEventListener("change", () => {
      this.stackConfig.only_stacks = Boolean(this.el.chkStackOnly.checked);
      this._persistSetting({ library_stack_only: this.stackConfig.only_stacks });
      if (this.stackMode) this.queryStacks();
    });
    this.el.btnAutoCullStacks?.addEventListener("click", () => this.autoCullVisibleStacks());
    this.el.btnUndoAutoCull?.addEventListener("click", () => this.undoAutoCullStacks());
    this.el.btnResetUnstacked?.addEventListener("click", () => this.resetUnstackedPhotos());
    this.el.btnStackExpandAll?.addEventListener("click", () => this.expandAllStacks());
    this.el.btnStackCollapseAll?.addEventListener("click", () => this.collapseAllStacks());
    this.el.btnStackExit?.addEventListener("click", () => this.toggleStackMode(false));
    this.el.btnFabWinner?.addEventListener("click", () => this.batchMarkSelectedSurvey("winner"));
    this.el.btnFabReject?.addEventListener("click", () => this.batchMarkSelectedSurvey("loser"));
    this.el.fabStars?.addEventListener("click", (e) => {
      const btn = e.target?.closest?.("[data-fab-rating]");
      if (!btn) return;
      const rating = Number(btn.dataset.fabRating || 0);
      if (rating >= 1 && rating <= 5) {
        this.batchRateSelected(rating);
      }
    });
    this.el.btnFabAutoTag?.addEventListener("click", () => this.autoTagSelection());
    this.el.btnFabCatalog?.addEventListener("click", () => this.onSendToCatalog?.());
    this.el.btnFabRename?.addEventListener("click", () => this.batchRenameSelection());
    this.el.btnFabClear?.addEventListener("click", () => this.clearSelection());
    this.el.btnSyncCancel?.addEventListener("click", () => this.cancelSync());
    this.el.btnSurvey?.addEventListener("click", () => this.openSurveyFromSelection());
    this.el.btnCopyFolder?.addEventListener("click", () => this.copySelectionToFolder());
    this.el.btnBatchRename?.addEventListener("click", () => this.batchRenameSelection());
    this.el.btnPhotobook?.addEventListener("click", () => this.openPhotobookFromSelection());
    this.el.btnGalleryExport?.addEventListener("click", () => this.openGalleryExportFromSelection());
    this.el.btnSendSession?.addEventListener("click", () => this.sendSelectionToSession());
    this.el.btnSendCatalog?.addEventListener("click", () => this.onSendToCatalog?.());
    this.el.btnEditedPreview?.addEventListener("click", () => {
      this.onToggleEditedPreview?.(!this.editedPreviewEnabled);
    });
    this.el.btnPairRawJpeg?.addEventListener("click", () => {
      const next = !this.pairRawJpeg;
      this.setPairRawJpeg(next, { reload: true });
      this.apiFetch("/api/settings", {
        method: "PATCH",
        body: { pair_raw_jpeg: next },
      }).catch(() => {});
      this.showToast(
        next
          ? "RAW + JPEG Pairing enabled (1 card per pair, synced actions)"
          : "RAW + JPEG Pairing disabled",
        "info"
      );
    });
    this.el.btnInspectorToggle?.addEventListener("click", () => this.toggleInspector());
    this._initInspectorResizer();
    this._ensureGridDelegatedEvents();

    this.el.grid?.addEventListener("scroll", () => {
      if (!this.showAllMode || this.highlightsMode || this.loadingMore || this.loadingQuery) return;
      if (this._hasPendingGridChunks()) return;
      if (this.items.length >= this.total) return;
      const g = this.el.grid;
      if (g.scrollTop + g.clientHeight >= g.scrollHeight - 480) {
        this.loadMoreShowAll();
      }
    });

    document.removeEventListener("keydown", this._onKeyDownBound);
    document.addEventListener("keydown", this._onKeyDownBound);
    document.removeEventListener("keyup", this._onKeyUpBound);
    document.addEventListener("keyup", this._onKeyUpBound);
    window.removeEventListener("blur", this._onWindowBlurBound);
    window.addEventListener("blur", this._onWindowBlurBound);

    this._ensureClearFiltersButton();
    this._updateClearFiltersButton();
    this.setEditedPreviewEnabled(this.editedPreviewEnabled, { bumpRev: false, rerender: false });
    this.setPairRawJpeg(this.pairRawJpeg, { reload: false });
    this.toggleInspector(this.inspectorOpen, { persist: false });
  }

  _ensureClearFiltersButton() {
    if (this.el.btnClearFiltersChip && this.el.btnClearFiltersChip.isConnected) {
      return this.el.btnClearFiltersChip;
    }
    const existing = document.getElementById("lib-clear-filters-btn");
    if (existing) {
      this.el.btnClearFiltersChip = existing;
      return existing;
    }
    const searchRow =
      document.querySelector(".lib-search-row") ||
      this.el.searchInput?.closest(".library-topbar-search") ||
      this.el.searchInput?.parentElement;
    if (!searchRow) return null;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.id = "lib-clear-filters-btn";
    btn.className = "btn btn-secondary btn-xs lib-clear-filters-btn hidden";
    btn.textContent = "Clear Filters (0)";
    btn.addEventListener("click", () => this.clearAllFilters());

    const searchBox = searchRow.querySelector(".lib-search-box");
    if (searchBox && searchBox.parentElement === searchRow) {
      searchBox.insertAdjacentElement("afterend", btn);
    } else if (this.el.searchInput && this.el.searchInput.parentElement === searchRow) {
      this.el.searchInput.insertAdjacentElement("afterend", btn);
    } else {
      searchRow.appendChild(btn);
    }
    this.el.btnClearFiltersChip = btn;
    return btn;
  }

  _renderParsedQueryChips() {
    const box = this.el.parsedChips;
    if (!box) return;
    const raw = String(this.filters.q || "").trim();
    if (!raw) {
      box.innerHTML = "";
      box.classList.add("hidden");
      return;
    }

    const positive = [];
    const negative = [];
    const seenPos = new Set();
    const seenNeg = new Set();
    const chunks = raw
      .split(/[,;]+/)
      .flatMap((c) => c.trim().split(/\s+(?=[+-])/))
      .map((s) => s.trim())
      .filter(Boolean);

    for (const chunk of chunks) {
      if (chunk.startsWith("-") && chunk.length > 1) {
        const term = chunk.slice(1).trim();
        const key = term.toLowerCase();
        if (term && !seenNeg.has(key)) {
          seenNeg.add(key);
          negative.push(term);
        }
      } else {
        const term = chunk.startsWith("+") ? chunk.slice(1).trim() : chunk;
        const key = term.toLowerCase();
        if (term && !seenPos.has(key)) {
          seenPos.add(key);
          positive.push(term);
        }
      }
    }

    if (!positive.length && !negative.length) {
      box.innerHTML = "";
      box.classList.add("hidden");
      return;
    }

    const chips = [];
    if (this.filters.semantic) {
      chips.push(`<span class="kw-chip" title="AI Visual Search active (CLIP / SigLIP 2)">AI Search</span>`);
    }
    for (const term of positive) {
      chips.push(`<span class="kw-chip kw-chip-pos" title="Include: ${escHtml(term)}">+ ${escHtml(term)}</span>`);
    }
    for (const term of negative) {
      chips.push(`<span class="kw-chip kw-chip-neg" title="Exclude: ${escHtml(term)}">&minus; ${escHtml(term)}</span>`);
    }
    if (positive.length === 0 && negative.length > 0) {
      chips.push(`<span class="kw-chip-warn">Add at least one positive term</span>`);
    }
    box.innerHTML = chips.join("");
    box.classList.remove("hidden");
  }

  _updateClearFiltersButton() {
    const btn = this._ensureClearFiltersButton();
    if (!btn) return;
    const count = this.countActiveFilters();
    btn.classList.toggle("hidden", count <= 0);
    btn.textContent = `Clear Filters (${count})`;
    btn.title = count > 0 ? `Clear ${count} active filter${count === 1 ? "" : "s"}` : "";
  }

  _getGridColumnCount() {
    if (this._virtualGrid?.active && this._virtualGrid.cols > 0) {
      return this._virtualGrid.cols;
    }
    const cards = this.el.grid ? Array.from(this.el.grid.querySelectorAll(".lib-card")) : [];
    if (cards.length <= 1) return 1;
    const firstTop = cards[0].offsetTop;
    let cols = 0;
    for (const card of cards) {
      if (card.offsetTop === firstTop) cols++;
      else break;
    }
    return Math.max(1, cols);
  }

  _onKeyDown(e) {
    const libWs = document.getElementById("library-workspace");
    if (!libWs || libWs.classList.contains("hidden")) return;
    if (this.viewMode !== "grid" || !this.el.grid || this.el.grid.classList.contains("hidden")) return;
    if (
      document.querySelector(
        ".modal-backdrop:not(.hidden), .survey-overlay:not(.hidden), .review-overlay:not(.hidden), .cmd-palette-backdrop:not(.hidden), .context-menu:not(.hidden), .lib-context-menu:not(.hidden), #photo-context-menu:not(.hidden)"
      )
    ) {
      return;
    }
    const target = e.target;
    const tag = (target?.tagName || "").toUpperCase();
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target?.isContentEditable) {
      return;
    }

    if (
      (e.ctrlKey || e.metaKey) &&
      !e.altKey &&
      !e.shiftKey &&
      (e.key === "z" || e.key === "Z") &&
      this._lastStackCullSnapshot
    ) {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.undoAutoCullStacks();
      return;
    }

    if (e.ctrlKey || e.metaKey || e.altKey) return;

    if (e.key === "Escape" && this.selectedPaths.size > 0) {
      e.preventDefault();
      e.stopImmediatePropagation();
      this.clearSelection();
      return;
    }

    if ((e.key === "\\" || e.code === "Backslash") && this.inspectorOpen && this.focusedPath) {
      e.preventDefault();
      if (!e.repeat) this.setInspectorRawPreviewHeld(true);
      return;
    }

    if (!Array.isArray(this.items) || this.items.length === 0) return;

    if (e.key === " " || e.code === "Space") {
      if (tag === "BUTTON" || tag === "A") return;
      const activePath = this.focusedPath || this.items[0]?.path;
      if (!activePath) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (!this.focusedPath) {
        this.setFocusedPath(activePath);
      }
      this.toggleSelectPath(activePath);
      return;
    }

    if (e.key === "i" || e.key === "I") {
      if (tag === "BUTTON" || tag === "A") return;
      e.preventDefault();
      this.toggleInspector();
      return;
    }

    if (e.key === "Enter") {
      if (tag === "BUTTON" || tag === "A") return;
      const activePath = this.focusedPath || this.items[0]?.path;
      if (!activePath) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (!this.focusedPath) {
        this.setFocusedPath(activePath);
      }
      const item = this.items.find((it) => it?.path === activePath);
      if (item && String(item.media_type || "").toLowerCase() === "video") {
        this.onOpenVideo?.(item);
      } else {
        this.onOpenSinglePreview?.(activePath);
      }
      return;
    }

    const isArrow =
      e.key === "ArrowRight" ||
      e.key === "ArrowLeft" ||
      e.key === "ArrowDown" ||
      e.key === "ArrowUp";
    if (!isArrow) return;

    const count = this.items.length;
    const curIdx = this.focusedPath ? this.items.findIndex((it) => it?.path === this.focusedPath) : -1;
    const cols = this._getGridColumnCount();
    let nextIdx = curIdx;

    if (e.key === "ArrowRight") {
      nextIdx = curIdx < 0 ? 0 : Math.min(count - 1, curIdx + 1);
    } else if (e.key === "ArrowLeft") {
      nextIdx = curIdx < 0 ? 0 : Math.max(0, curIdx - 1);
    } else if (e.key === "ArrowDown") {
      nextIdx = curIdx < 0 ? 0 : Math.min(count - 1, curIdx + cols);
    } else if (e.key === "ArrowUp") {
      nextIdx = curIdx < 0 ? 0 : Math.max(0, curIdx - cols);
    }

    const nextItem = this.items[nextIdx];
    if (!nextItem?.path) return;

    e.preventDefault();
    e.stopImmediatePropagation();
    this.setFocusedPath(nextItem.path);
    const cards = this.el.grid.querySelectorAll(".lib-card");
    const cardEl =
      Array.from(cards).find((c) => (c.getAttribute("data-lib-path") ?? c.dataset?.libPath) === nextItem.path) ||
      (!this._virtualGrid?.active ? cards[nextIdx] : null);
    if (cardEl) {
      cardEl.focus?.({ preventScroll: true });
      cardEl.scrollIntoView?.({ block: "nearest" });
    }
  }

  _onKeyUp(e) {
    if ((e.key === "\\" || e.code === "Backslash") && this._rawPreviewHeld) {
      this.setInspectorRawPreviewHeld(false);
    }
  }

  _buildInspectorPreviewUrl(path, raw = false) {
    if (!path) return "";
    return this._withPreviewRev(
      `/api/image?path=${encodeURIComponent(path)}&max_dim=1400${raw ? "&raw_preview=1" : ""}`
    );
  }

  setInspectorRawPreviewHeld(active) {
    const next = Boolean(active && this.inspectorOpen && this.focusedPath);
    this._rawPreviewHeld = next;
    const panel = this.el.inspectorPanel;
    if (!panel) return;
    panel.querySelector("#lib-insp-raw-pill")?.classList.toggle("hidden", !next);
    const holdBtn = panel.querySelector("#btn-lib-insp-raw-hold");
    holdBtn?.classList.toggle("active", next);
    holdBtn?.setAttribute("aria-pressed", String(next));
    const imgEl = panel.querySelector("#lib-insp-img");
    if (imgEl && this.focusedPath) {
      const nextUrl = this._buildInspectorPreviewUrl(this.focusedPath, next);
      if (imgEl.getAttribute("src") !== nextUrl) {
        imgEl.src = nextUrl;
      }
    }
  }

  _persistSetting(patch) {
    if (!patch || typeof patch !== "object") return;
    this.apiFetch("/api/settings", { method: "PATCH", body: patch }).catch(() => {});
  }

  applyPersistedSettings(settings) {
    if (!settings || typeof settings !== "object") return;

    if (typeof settings.library_ai_search === "boolean") {
      this.filters.semantic = settings.library_ai_search;
      if (this.el.semanticToggle) {
        this.el.semanticToggle.checked = this.filters.semantic;
      }
      this._renderParsedQueryChips();
    }

    if (typeof settings.library_auto_watch === "boolean") {
      this._persistedAutoWatch = settings.library_auto_watch;
      this._updateAutoWatchUI(this._persistedAutoWatch);
    }

    if (typeof settings.library_include_offline === "boolean") {
      this.filters.include_offline = settings.library_include_offline;
      const offlineChk = this.el.facetsSidebar?.querySelector("#chk-lib-include-offline");
      if (offlineChk) offlineChk.checked = this.filters.include_offline;
    }

    if (typeof settings.library_show_all === "boolean") {
      this.showAllMode = settings.library_show_all;
      this.filters.limit = this.showAllMode ? this.showAllBatchSize : this.pageLimit;
      try {
        localStorage.setItem("dupfinder_lib_show_all", this.showAllMode ? "1" : "0");
      } catch {
        // ignore storage quota errors
      }
    }

    if (typeof settings.library_show_edited === "boolean") {
      this.setEditedPreviewEnabled(settings.library_show_edited, { bumpRev: false, rerender: false });
    } else if (typeof settings.show_catalog_edited_previews === "boolean") {
      this.setEditedPreviewEnabled(settings.show_catalog_edited_previews, { bumpRev: false, rerender: false });
    }
    if (typeof settings.pair_raw_jpeg === "boolean") {
      this.setPairRawJpeg(settings.pair_raw_jpeg, { reload: false });
    }

    if (typeof settings.library_sort === "string" && settings.library_sort.trim()) {
      const sortVal = settings.library_sort.trim();
      this.filters.sort = sortVal;
      if (this.el.sortSelect) {
        const hasOpt = Array.from(this.el.sortSelect.options || []).some((o) => o.value === sortVal);
        if (hasOpt) this.el.sortSelect.value = sortVal;
      }
    }

    if (typeof settings.library_inspector_collapsed === "boolean") {
      const shouldBeOpen = !settings.library_inspector_collapsed;
      this.toggleInspector(shouldBeOpen, { persist: false });
      try {
        localStorage.setItem("dupfinder_lib_inspector", shouldBeOpen ? "1" : "0");
      } catch {
        // ignore storage quota errors
      }
    }

    if (typeof settings.library_stack_mode === "string" && (settings.library_stack_mode === "visual" || settings.library_stack_mode === "burst")) {
      this.stackConfig.mode = settings.library_stack_mode;
    }
    if (typeof settings.library_stack_sensitivity === "string" && ["strict", "balanced", "loose"].includes(settings.library_stack_sensitivity)) {
      this.stackConfig.stack_sensitivity = settings.library_stack_sensitivity;
    }
    if (typeof settings.library_stack_window === "number" && Number.isFinite(settings.library_stack_window) && settings.library_stack_window >= 5) {
      this.stackConfig.time_window_sec = Math.round(settings.library_stack_window);
    }
    if (typeof settings.library_stack_only === "boolean") {
      this.stackConfig.only_stacks = settings.library_stack_only;
    }
    if (typeof settings.library_stack_similar === "boolean") {
      this.stackMode = settings.library_stack_similar;
    }
    this._syncStackBarUi();
  }

  markDirty(paths = null) {
    this._dirty = true;
    this.invalidateExifCache(paths);
  }

  async activate() {
    if (this._dirty) {
      this._dirty = false;
    }
    await Promise.all([this.refreshAll(), this.pollSyncStatus(), this.loadWatcherStatus()]);
  }

  _updateAutoWatchUI(enabled) {
    this.autoWatchEnabled = Boolean(enabled);
    const btn = this.el.btnAutoWatch;
    if (!btn) return;
    btn.classList.toggle("active", this.autoWatchEnabled);
    btn.setAttribute("aria-pressed", String(this.autoWatchEnabled));
    btn.textContent = this.autoWatchEnabled ? "Auto-Sync: On" : "Auto-Sync: Off";
  }

  async loadWatcherStatus() {
    try {
      const data = await this.apiFetch("/api/library/watcher/status");
      let enabled = Boolean(data?.enabled ?? data?.running ?? data?.active);
      if (this._persistedAutoWatch === true && !enabled && !this._autoWatchSyncedOnce) {
        this._autoWatchSyncedOnce = true;
        try {
          const toggled = await this.apiFetch("/api/library/watcher/toggle", {
            method: "POST",
            body: { enabled: true },
          });
          enabled = Boolean(toggled?.enabled ?? toggled?.running ?? true);
        } catch {
          // keep server status if watcher cannot start
        }
      }
      this._updateAutoWatchUI(enabled);
    } catch {
      // ignore if watcher endpoint is unavailable
    }
  }

  async toggleAutoWatch() {
    if (this._autoWatchBusy) return;
    this._autoWatchBusy = true;
    const targetEnabled = !this.autoWatchEnabled;
    if (this.el.btnAutoWatch) this.el.btnAutoWatch.disabled = true;
    try {
      const res = await this.apiFetch("/api/library/watcher/toggle", {
        method: "POST",
        body: { enabled: targetEnabled },
      });
      const nextEnabled = Boolean(res?.enabled ?? res?.running ?? targetEnabled);
      this._persistedAutoWatch = nextEnabled;
      this._autoWatchSyncedOnce = true;
      this._updateAutoWatchUI(nextEnabled);
      this._persistSetting({ library_auto_watch: nextEnabled });
      this.showToast(
        nextEnabled
          ? "Library Auto-Sync enabled — watching online folders for new photos."
          : "Library Auto-Sync disabled.",
        nextEnabled ? "success" : "info"
      );
    } catch (err) {
      this.showToast(`Auto-Sync toggle failed: ${err.message}`, "error");
    } finally {
      this._autoWatchBusy = false;
      if (this.el.btnAutoWatch) this.el.btnAutoWatch.disabled = false;
    }
  }

  async refreshAll() {
    await Promise.all([
      this.loadRoots(),
      this.loadCollections(),
      this.loadTimeline(),
      this.loadFacets(),
      this.queryItems(),
    ]);
  }

  async loadCollections() {
    try {
      const data = await this.apiFetch("/api/library/collections");
      this.collections = Array.isArray(data?.collections) ? data.collections : [];
      if (
        this.filters.collection_id !== null &&
        !this.collections.some((c) => String(c.id) === String(this.filters.collection_id))
      ) {
        this.filters.collection_id = null;
      }
      this.renderFacets();
    } catch {
      this.collections = [];
    }
  }

  async deleteCollection(collectionId, name) {
    try {
      await this.apiFetch(`/api/library/collections/${encodeURIComponent(collectionId)}`, {
        method: "DELETE",
      });
      if (String(this.filters.collection_id) === String(collectionId)) {
        this.filters.collection_id = null;
      }
      this.showToast(`Deleted album "${name}".`, "info");
      await Promise.all([this.loadCollections(), this.queryItems()]);
    } catch (err) {
      this.showToast(`Could not delete album: ${err.message}`, "error");
    }
  }

  getActiveQuerySnapshot() {
    const f = this.filters;
    const snap = {};
    if (f.q.trim()) snap.q = f.q.trim();
    if (f.semantic) snap.semantic = true;
    const selRoots = this._getSelectedRootIds();
    if (selRoots.length === 1) snap.root_id = selRoots[0];
    if (selRoots.length > 0) snap.root_ids = selRoots;
    if (f.year !== null) snap.year = f.year;
    if (f.month !== null) snap.month = f.month;
    if (f.camera) snap.camera = f.camera;
    if (f.lens) snap.lens = f.lens;
    if (f.place) snap.place = f.place;
    if (f.person) snap.person = f.person;
    if (f.tag) snap.tag = f.tag;
    if (f.is_blink) snap.is_blink = true;
    if (f.any_smile) snap.any_smile = true;
    if (f.any_eye_contact) snap.any_eye_contact = true;
    if (f.clutter_type) snap.clutter_type = f.clutter_type;
    if (f.exposure_status) snap.exposure_status = f.exposure_status;
    if (f.edited_only) snap.edited_only = true;
    if (f.lat_min !== null) snap.lat_min = f.lat_min;
    if (f.lat_max !== null) snap.lat_max = f.lat_max;
    if (f.lon_min !== null) snap.lon_min = f.lon_min;
    if (f.lon_max !== null) snap.lon_max = f.lon_max;
    if (f.media_type) snap.media_type = f.media_type;
    if (f.min_rating !== null) snap.min_rating = f.min_rating;
    if (f.xmp_label) snap.xmp_label = f.xmp_label;
    if (f.survey_mark) snap.survey_mark = f.survey_mark;
    if (f.catalog_status) snap.catalog_status = f.catalog_status;
    return snap;
  }

  applySmartQuery(query = {}) {
    const qObj = query && typeof query === "object" ? query : {};
    this.filters.q = typeof qObj.q === "string" ? qObj.q : "";
    if (typeof qObj.semantic === "boolean") {
      this.filters.semantic = qObj.semantic;
      if (this.el.semanticToggle) this.el.semanticToggle.checked = qObj.semantic;
    }
    if (Array.isArray(qObj.root_ids)) {
      this._setSelectedRootIds(qObj.root_ids);
    } else if (qObj.root_id !== undefined && qObj.root_id !== null) {
      this._setSelectedRootIds([qObj.root_id]);
    } else {
      this._setSelectedRootIds([]);
    }
    this.filters.year = qObj.year ?? null;
    this.filters.month = qObj.month ?? null;
    this.filters.camera = qObj.camera || null;
    this.filters.lens = qObj.lens || null;
    this.filters.place = qObj.place || null;
    this.filters.person = qObj.person || null;
    this.filters.tag = qObj.tag || null;
    this.filters.is_blink = Boolean(qObj.is_blink);
    this.filters.any_smile = Boolean(qObj.any_smile);
    this.filters.any_eye_contact = Boolean(qObj.any_eye_contact);
    this.filters.clutter_type = qObj.clutter_type || null;
    this.filters.exposure_status = qObj.exposure_status || null;
    this.filters.edited_only = Boolean(qObj.edited_only);
    this.filters.lat_min = qObj.lat_min ?? null;
    this.filters.lat_max = qObj.lat_max ?? null;
    this.filters.lon_min = qObj.lon_min ?? null;
    this.filters.lon_max = qObj.lon_max ?? null;
    this.filters.region_label = null;
    this.filters.media_type = qObj.media_type || null;
    this.filters.collection_id = null;
    this.filters.min_rating = qObj.min_rating ?? null;
    this.filters.xmp_label = qObj.xmp_label || null;
    this.filters.survey_mark = qObj.survey_mark || null;
    this.filters.catalog_status = qObj.catalog_status || null;
    this.filters.offset = 0;
    if (this.el.searchInput) this.el.searchInput.value = this.filters.q;
    this._renderParsedQueryChips();
    this._updateClearFiltersButton();
    this.renderFacets();
    return this.stackMode ? this.queryStacks() : this.queryItems();
  }

  _getSelectedRootIds() {
    const arr = Array.isArray(this.filters.root_ids) ? this.filters.root_ids : [];
    const cleaned = [...new Set(arr.map((r) => String(r)).filter(Boolean))];
    if (cleaned.length > 0) return cleaned;
    if (this.filters.root_id !== null && this.filters.root_id !== undefined && String(this.filters.root_id)) {
      return [String(this.filters.root_id)];
    }
    return [];
  }

  _setSelectedRootIds(ids) {
    const cleaned = [...new Set((Array.isArray(ids) ? ids : []).map((r) => String(r)).filter(Boolean))];
    this.filters.root_ids = cleaned;
    this.filters.root_id = cleaned.length === 1 ? cleaned[0] : null;
  }

  _appendRootParams(params) {
    const selRoots = this._getSelectedRootIds();
    if (selRoots.length === 1) {
      params.set("root_id", selRoots[0]);
    } else if (selRoots.length > 1) {
      params.set("root_ids", selRoots.join(","));
    }
  }

  async loadRoots() {
    try {
      const data = await this.apiFetch("/api/library/roots");
      this.roots = Array.isArray(data?.roots) ? data.roots : [];
      this.stats = data?.stats || {};
      const validIds = new Set(this.roots.map((r) => String(r.id)));
      this._setSelectedRootIds(this._getSelectedRootIds().filter((id) => validIds.has(id)));
      this.renderFacets();
      this._updateToolbarButtons();
    } catch (err) {
      this.showToast(`Failed to load library roots: ${err.message}`, "error");
    }
  }

  async loadTimeline() {
    try {
      const params = new URLSearchParams({
        granularity: "month",
        include_offline: this.filters.include_offline ? "true" : "false",
      });
      this._appendRootParams(params);
      const data = await this.apiFetch(`/api/library/timeline?${params.toString()}`);
      const monthly = Array.isArray(data?.buckets) ? data.buckets : [];
      // Sort chronologically ascending (oldest -> newest left-to-right)
      monthly.sort((a, b) => {
        const ya = Number(a.year || 0);
        const yb = Number(b.year || 0);
        if (ya !== yb) return ya - yb;
        return Number(a.month || 0) - Number(b.month || 0);
      });
      this.timeline.monthBuckets = monthly;
      this.timeline.buckets = this._getTimelineBuckets();
      this.renderTimeline();
    } catch (err) {
      if (this.el.timelineWrap) {
        this.el.timelineWrap.innerHTML = `<div class="lib-timeline-empty">Timeline unavailable: ${escHtml(err.message)}</div>`;
      }
    }
  }

  _getTimelineBuckets() {
    const monthly = Array.isArray(this.timeline.monthBuckets) ? this.timeline.monthBuckets : [];
    if (this.timeline.granularity === "month") {
      if (!monthly.length) return [];
      const counts = new Array(12).fill(0);
      const yearsPerMonth = Array.from({ length: 12 }, () => new Set());
      for (const b of monthly) {
        const mo = Number(b.month || 0);
        const cnt = Number(b.count || 0);
        const yr = Number(b.year || 0);
        if (mo >= 1 && mo <= 12 && cnt > 0) {
          counts[mo - 1] += cnt;
          if (yr > 0) yearsPerMonth[mo - 1].add(yr);
        }
      }
      return counts.map((count, idx) => ({
        year: null,
        month: idx + 1,
        count,
        years: [...yearsPerMonth[idx]].sort((a, b) => a - b),
      }));
    }
    const byYear = new Map();
    for (const b of monthly) {
      const yr = Number(b.year || 0);
      if (!yr) continue;
      byYear.set(yr, (byYear.get(yr) || 0) + Number(b.count || 0));
    }
    return [...byYear.entries()]
      .sort((a, b) => a[0] - b[0])
      .map(([year, count]) => ({ year, month: null, count }));
  }

  _getMonthsForYear(year) {
    const monthly = Array.isArray(this.timeline.monthBuckets) ? this.timeline.monthBuckets : [];
    const yrNum = Number(year);
    return monthly
      .filter((b) => Number(b.year) === yrNum && b.month !== null && b.month !== undefined && Number(b.count || 0) > 0)
      .sort((a, b) => Number(a.month) - Number(b.month));
  }

  async loadFacets() {
    try {
      const params = new URLSearchParams({
        include_offline: this.filters.include_offline ? "true" : "false",
      });
      this._appendRootParams(params);
      const data = await this.apiFetch(`/api/library/facets?${params.toString()}`);
      this.facets = data?.facets || null;
      this.renderFacets();
    } catch {
      this.facets = null;
      this.renderFacets();
    }
  }

  _buildQueryParams(offsetOverride = null) {
    const effOffset = offsetOverride === null ? this.filters.offset : offsetOverride;
    const params = new URLSearchParams({
      sort: this.filters.sort,
      limit: String(this.filters.limit),
      offset: String(effOffset),
      include_offline: this.filters.include_offline ? "true" : "false",
      semantic: this.filters.semantic ? "true" : "false",
      sensitivity: this.filters.sensitivity || "balanced",
      pair_raw_jpeg: this.pairRawJpeg ? "true" : "false",
    });
    if (this.filters.q.trim()) params.set("q", this.filters.q.trim());
    this._appendRootParams(params);
    if (this.filters.year !== null) params.set("year", String(this.filters.year));
    if (this.filters.month !== null) params.set("month", String(this.filters.month));
    if (this.filters.camera) params.set("camera", this.filters.camera);
    if (this.filters.lens) params.set("lens", this.filters.lens);
    if (this.filters.place) params.set("place", this.filters.place);
    if (this.filters.person) params.set("person", this.filters.person);
    if (this.filters.tag) params.set("tag", this.filters.tag);
    if (this.filters.is_blink) params.set("is_blink", "true");
    if (this.filters.any_smile) params.set("any_smile", "true");
    if (this.filters.any_eye_contact) params.set("any_eye_contact", "true");
    if (this.filters.clutter_type) params.set("clutter_type", this.filters.clutter_type);
    if (this.filters.exposure_status) params.set("exposure_status", this.filters.exposure_status);
    if (this.filters.edited_only) params.set("edited_only", "true");
    if (this.filters.lat_min !== null) params.set("lat_min", String(this.filters.lat_min));
    if (this.filters.lat_max !== null) params.set("lat_max", String(this.filters.lat_max));
    if (this.filters.lon_min !== null) params.set("lon_min", String(this.filters.lon_min));
    if (this.filters.lon_max !== null) params.set("lon_max", String(this.filters.lon_max));
    if (this.filters.media_type) params.set("media_type", this.filters.media_type);
    if (this.filters.collection_id !== null) params.set("collection_id", String(this.filters.collection_id));
    if (this.filters.min_rating !== null) params.set("min_rating", String(this.filters.min_rating));
    if (this.filters.xmp_label) params.set("xmp_label", this.filters.xmp_label);
    if (this.filters.survey_mark) params.set("survey_mark", this.filters.survey_mark);
    if (this.filters.catalog_status) params.set("catalog_status", this.filters.catalog_status);
    return params;
  }

  async setShowAllMode(enabled, { persist = true } = {}) {
    const next = Boolean(enabled);
    this.showAllMode = next;
    this.filters.limit = next ? this.showAllBatchSize : this.pageLimit;
    this.filters.offset = 0;
    if (persist) {
      try {
        localStorage.setItem("dupfinder_lib_show_all", next ? "1" : "0");
      } catch {
        // ignore storage quota errors
      }
      this._persistSetting({ library_show_all: next });
    }
    if (this.el.grid) {
      this.el.grid.scrollTop = 0;
    }
    await this.queryItems();
  }

  async loadMoreShowAll() {
    if (
      !this.showAllMode ||
      this.highlightsMode ||
      this.loadingQuery ||
      this.loadingMore ||
      this.items.length >= this.total
    ) {
      return;
    }
    const epoch = this._queryEpoch;
    this.loadingMore = true;
    this.renderPagination();
    try {
      const params = this._buildQueryParams(this.items.length);
      if (this.nextCursor) {
        params.set("cursor", this.nextCursor);
      }
      const data = await this.apiFetch(`/api/library/query?${params.toString()}`);
      if (epoch !== this._queryEpoch || !this.showAllMode) return;
      const incoming = Array.isArray(data?.items) ? data.items : [];
      const seen = new Set(this.items.map((it) => String(it?.path || "")));
      const newItems = incoming.filter((it) => it?.path && !seen.has(String(it.path)));
      this.total = Number(data?.total ?? this.total);
      this.nextCursor = data?.next_cursor || null;
      if (newItems.length > 0) {
        const startIdx = this.items.length;
        this.items.push(...newItems);
        this._appendGridItems(newItems, startIdx);
      } else {
        this.total = Math.min(this.total, this.items.length);
      }
      this.renderStatusBar();
      this._updateToolbarButtons();
    } catch (err) {
      this.showToast(`Failed loading more photos: ${err.message}`, "error");
    } finally {
      this.loadingMore = false;
      this.renderPagination();
    }
  }

  async queryItems() {
    if (this.stackMode) {
      return this.queryStacks();
    }
    this._cancelPendingGridChunks();
    this.timeTravel = null;
    this.highlightsMode = null;
    this.loadingQuery = true;
    this.loadingMore = false;
    const epoch = ++this._queryEpoch;
    const params = this._buildQueryParams();

    const cursorSigParams = new URLSearchParams(params);
    cursorSigParams.delete("offset");
    const cursorQueryKey = cursorSigParams.toString();
    const queryChanged = cursorQueryKey !== this._lastCursorQueryKey;
    if (queryChanged) {
      this._lastCursorQueryKey = cursorQueryKey;
      this.cursorStack = new Map([[0, null]]);
      this.nextCursor = null;
    }
    if (this.filters.offset <= 0) {
      this.cursorStack.set(0, null);
    } else if (this.cursorStack.has(this.filters.offset)) {
      const pageCursor = this.cursorStack.get(this.filters.offset);
      if (pageCursor) {
        params.set("cursor", pageCursor);
      }
    }

    try {
      const data = await this.apiFetch(`/api/library/query?${params.toString()}`);
      if (epoch !== this._queryEpoch) return;
      this.items = Array.isArray(data?.items) ? data.items : [];
      this.total = Number(data?.total ?? this.items.length);
      this._pairedCount = Number(data?.paired_count || 0);
      this.nextCursor = data?.next_cursor || null;
      if (this.nextCursor) {
        this.cursorStack.set(this.filters.offset + this.filters.limit, this.nextCursor);
      } else {
        this.cursorStack.delete(this.filters.offset + this.filters.limit);
      }
      this.tookMs = Number(data?.took_ms ?? 0);
      this.semanticUsed = Boolean(data?.semantic_used);
      this.parsedSources = Array.isArray(data?.parsed_sources) ? data.parsed_sources.filter(Boolean) : [];
      this.parsedSummary = String(data?.parsed_summary || "");
      if (this.items.length > 0) {
        if (!this.focusedPath || !this.items.some((it) => it.path === this.focusedPath)) {
          this.focusedPath = this.items[0].path || null;
        }
      } else {
        this.focusedPath = null;
      }
      if (queryChanged || this.filters.offset <= 0) {
        const scrollEl = this._virtualGrid?.scrollEl || this._resolveVirtualScrollContainer();
        if (scrollEl && typeof scrollEl.scrollTop === "number") {
          scrollEl.scrollTop = 0;
        }
        if (this.el.grid && this.el.grid !== scrollEl) {
          this.el.grid.scrollTop = 0;
        }
        if (this._virtualGrid) {
          this._virtualGrid.startIdx = 0;
          this._virtualGrid.endIdx = 0;
        }
      }
      this.renderGrid();
      this.renderStatusBar();
      this.renderPagination();
      this._updateToolbarButtons();
      this._updateClearFiltersButton();
      if (this.inspectorOpen) {
        this.renderInspector();
      }
    } catch (err) {
      if (epoch !== this._queryEpoch) return;
      this.showToast(`Library query failed: ${err.message}`, "error");
      if (this.el.grid) {
        this._teardownVirtualGrid();
        this.el.grid.innerHTML = `<div class="empty-state"><h3>Library Query Error</h3><p>${escHtml(err.message)}</p></div>`;
      }
    } finally {
      if (epoch === this._queryEpoch) {
        this.loadingQuery = false;
      }
    }
  }

  async addRootFolder() {
    try {
      const picked = await this.apiFetch("/api/dialog/folder", { method: "POST" });
      const path = String(picked?.path || "").trim();
      if (!path) return;
      await this.apiFetch("/api/library/roots", {
        method: "POST",
        body: { path, label: "", is_protected: false },
      });
      this.showToast(`Added "${getBasename(path)}" to Persistent Library.`, "success");
      await this.loadRoots();
      await this.startSync();
    } catch (err) {
      this.showToast(`Failed to add library folder: ${err.message}`, "error");
    }
  }

  async removeRootFolder(rootId, label) {
    try {
      await this.apiFetch(`/api/library/roots/${encodeURIComponent(rootId)}`, { method: "DELETE" });
      this._setSelectedRootIds(this._getSelectedRootIds().filter((id) => id !== String(rootId)));
      this.showToast(`Removed "${label}" from Library index (files on disk untouched).`, "info");
      await this.refreshAll();
    } catch (err) {
      this.showToast(`Failed to remove library folder: ${err.message}`, "error");
    }
  }

  async startSync() {
    if (this.syncRunning) return;
    if (!this.roots.length) {
      this.showToast("Add a library folder first before syncing.", "info");
      return;
    }
    try {
      await this.apiFetch("/api/library/sync", {
        method: "POST",
        body: {
          root_id: this.filters.root_id,
          force_reindex: false,
          compute_clip: true,
        },
      });
      this.syncRunning = true;
      this._updateToolbarButtons();
      this._startSyncPolling();
    } catch (err) {
      this.showToast(`Library sync failed to start: ${err.message}`, "error");
    }
  }

  async cancelSync() {
    try {
      await this.apiFetch("/api/library/sync/cancel", { method: "POST" });
      this.showToast("Cancelling library sync…", "info");
    } catch (err) {
      this.showToast(`Cancel failed: ${err.message}`, "error");
    }
  }

  _startSyncPolling() {
    if (this.syncPollTimer) clearInterval(this.syncPollTimer);
    this.pollSyncStatus();
    this.syncPollTimer = setInterval(() => this.pollSyncStatus(), 750);
  }

  _stopSyncPolling() {
    if (this.syncPollTimer) {
      clearInterval(this.syncPollTimer);
      this.syncPollTimer = null;
    }
  }

  async pollSyncStatus() {
    try {
      const st = await this.apiFetch("/api/library/sync/status");
      const wasRunning = this.syncRunning;
      this.syncRunning = Boolean(st?.running);
      this.renderSyncBar(st);
      this._updateToolbarButtons();

      if (this.syncRunning && !this.syncPollTimer) {
        this._startSyncPolling();
      } else if (!this.syncRunning && wasRunning) {
        this._stopSyncPolling();
        if (st?.error) {
          this.showToast(`Library sync finished with error: ${st.error}`, "error");
        } else {
          const added = Number(st?.added ?? 0);
          const updated = Number(st?.updated ?? 0);
          const removed = Number(st?.removed ?? 0);
          this.showToast(
            `Library sync complete (+${added} added, ${updated} updated, -${removed} removed).`,
            "success"
          );
        }
        await this.refreshAll();
      }
    } catch {
      this._stopSyncPolling();
    }
  }

  renderSyncBar(st) {
    if (!this.el.syncBar) return;
    if (!st || !st.running) {
      this.el.syncBar.classList.add("hidden");
      this.el.syncBar.innerHTML = "";
      return;
    }
    const processed = Number(st.processed ?? 0);
    const total = Number(st.total ?? 0);
    const pct = total > 0 ? Math.min(100, Math.round((processed / total) * 100)) : 0;
    const rootName = st.current_root ? getBasename(st.current_root) : "";
    const phase = String(st.phase || "Syncing");
    const countsText = `+${Number(st.added ?? 0)} · ~${Number(st.updated ?? 0)} · -${Number(st.removed ?? 0)}`;

    this.el.syncBar.classList.remove("hidden");
    this.el.syncBar.innerHTML = `
      <div class="lib-sync-meta">
        <span><strong>${escHtml(phase)}</strong>${rootName ? ` &middot; ${escHtml(rootName)}` : ""}</span>
        <span>${processed.toLocaleString()}${total > 0 ? ` / ${total.toLocaleString()} (${pct}%)` : ""} &middot; ${escHtml(countsText)}</span>
      </div>
      <div class="progress-track">
        <div class="progress-fill" style="width: ${pct}%"></div>
      </div>
    `;
  }

  _updateToolbarButtons() {
    if (this.el.btnSync) {
      this.el.btnSync.disabled = this.syncRunning || this.roots.length === 0;
      this.el.btnSync.textContent = this.syncRunning ? "Syncing…" : "Sync Library";
    }
    if (this.el.btnOcrScan) {
      this.el.btnOcrScan.disabled = this.ocrRunning || (this.selectedPaths.size === 0 && this.items.length === 0);
      this.el.btnOcrScan.textContent = this.ocrRunning ? "Scanning OCR…" : "Scan OCR";
    }
    if (this.el.btnVideoIndex) {
      this.el.btnVideoIndex.disabled = this.videoIndexRunning || this.roots.length === 0;
      this.el.btnVideoIndex.textContent = this.videoIndexRunning ? "Indexing Videos…" : "Index Videos";
    }
    if (this.el.btnSyncCancel) {
      this.el.btnSyncCancel.classList.toggle("hidden", !this.syncRunning);
    }
    if (this.el.btnSurvey) {
      const selCount = this.selectedPaths.size;
      this.el.btnSurvey.disabled = this.items.length === 0 && selCount === 0;
      this.el.btnSurvey.textContent = selCount > 0 ? `Survey Selected (${selCount})` : "Survey Page";
    }
    if (this.el.btnCopyFolder) {
      const selCount = this.selectedPaths.size;
      this.el.btnCopyFolder.disabled = this.items.length === 0 && selCount === 0;
      this.el.btnCopyFolder.textContent = selCount > 0 ? `Copy (${selCount})…` : "Copy to Folder…";
    }
    if (this.el.btnBatchRename) {
      const selCount = this.selectedPaths.size;
      this.el.btnBatchRename.disabled = this.items.length === 0 && selCount === 0;
      this.el.btnBatchRename.textContent = selCount > 0 ? `Batch Rename (${selCount})…` : "Batch Rename…";
    }
    if (this.el.btnPhotobook) {
      const selCount = this.selectedPaths.size;
      this.el.btnPhotobook.disabled = this.items.length === 0 && selCount === 0;
    }
    if (this.el.btnGalleryExport) {
      const selCount = this.selectedPaths.size;
      this.el.btnGalleryExport.disabled =
        this.items.length === 0 && selCount === 0 && this.filters.collection_id === null;
    }
    if (this.el.btnSendSession) {
      this.el.btnSendSession.disabled = this.selectedPaths.size === 0 && this.roots.length === 0;
    }
    this._updateCatalogButton();
    this._updateClearFiltersButton();
    this._updateFloatingActionBar();
  }

  _updateFloatingActionBar() {
    const bar = this.el.floatingActionBar;
    if (!bar) return;
    const count = this.selectedPaths.size;
    bar.classList.toggle("hidden", count === 0);
    if (this.el.fabCount) {
      this.el.fabCount.textContent = `${count} selected`;
    }
    if (this.el.btnFabCatalog) {
      const connected = Boolean(this.catalogState?.connected);
      this.el.btnFabCatalog.textContent = connected ? (this.catalogState.label || "LR / DT") : "LR / DT";
    }
  }

  clearSelection() {
    if (this.selectedPaths.size === 0) return;
    const prev = [...this.selectedPaths];
    this.selectedPaths.clear();
    this._lastSelectedPath = null;
    if (!this.patchCardsInPlace(prev) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  batchMarkSelectedSurvey(kind) {
    const selected = [...this.selectedPaths];
    if (!selected.length) return;
    const paths = this._expandPathsWithPairs(selected);
    const isWinner = kind === "winner";
    const prevWinners = [...this.winnerPaths];
    const prevLosers = [...this.loserPaths];
    for (const p of paths) {
      if (isWinner) {
        this.winnerPaths.add(p);
        this.loserPaths.delete(p);
      } else {
        this.loserPaths.add(p);
        this.winnerPaths.delete(p);
      }
    }
    this.onBatchSurveyOutcome?.({
      winnerPaths: isWinner ? paths : [],
      knockedOutPaths: isWinner ? [] : paths,
    });
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: [...this.winnerPaths], losers: [...this.loserPaths] },
    }).catch((err) => {
      this.setSurveyMarks(prevWinners, prevLosers);
      this.renderStatusBar();
      this._updateToolbarButtons();
      this.showToast(`Failed to save culling marks: ${err?.message || "request failed"}`, "error");
    });
    if (!this.patchCardsInPlace(selected) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
    this.loadFacets();
    this.showToast(
      isWinner
        ? `★ Marked ${selected.length} photo${selected.length === 1 ? "" : "s"} as Winner`
        : `✕ Marked ${selected.length} photo${selected.length === 1 ? "" : "s"} as Rejected`,
      "success"
    );
  }

  async batchRateSelected(rating) {
    if (this._batchRatingBusy) return;
    const paths = [...this.selectedPaths];
    if (!paths.length) return;
    const val = Math.max(0, Math.min(5, Math.round(Number(rating) || 0)));
    this._batchRatingBusy = true;
    try {
      await this.apiFetch("/api/xmp/metadata", {
        method: "POST",
        body: { paths, rating: val },
      });
      this.applyXmpPatch(paths, { rating: val });
      for (const p of paths) {
        this.onQuickXmpSynced?.(p, { rating: val });
      }
      this.loadFacets();
      this.showToast(
        val > 0
          ? `Saved ${val}★ to ${paths.length} photo${paths.length === 1 ? "" : "s"} (.xmp)`
          : `Cleared star rating on ${paths.length} photo${paths.length === 1 ? "" : "s"}`,
        "success"
      );
    } catch (err) {
      this.showToast(`Batch XMP rating failed: ${err.message}`, "error");
    } finally {
      this._batchRatingBusy = false;
    }
  }

  autoTagSelection() {
    const paths = [...this.selectedPaths];
    if (!paths.length) return;
    if (typeof this.onOpenAutoTag === "function") {
      this.onOpenAutoTag(paths);
    } else {
      this.onAutoTag?.(paths[0]);
    }
  }

  _getVisibleOrderedPaths() {
    if (this._virtualGrid?.active) {
      return this.items.map((it) => String(it?.path || "")).filter(Boolean);
    }
    const grid = this.el.grid;
    if (grid) {
      const domPaths = Array.from(grid.querySelectorAll(".lib-card[data-lib-path]"))
        .map((c) => String(c.getAttribute("data-lib-path") || ""))
        .filter(Boolean);
      if (domPaths.length > 0) return domPaths;
    }
    return this.items.map((it) => String(it?.path || "")).filter(Boolean);
  }

  syncCatalogButton({ connected = false, label = "Send to LR", title = "" } = {}) {
    this.catalogState = { connected: Boolean(connected), label: label || "Send to LR", title: title || "" };
    this._updateCatalogButton();
    this._updateClearFiltersButton();
    this._updateFloatingActionBar();
  }

  _updateFloatingActionBar() {
    const bar = this.el.floatingActionBar;
    if (!bar) return;
    const count = this.selectedPaths.size;
    bar.classList.toggle("hidden", count === 0);
    if (this.el.fabCount) {
      this.el.fabCount.textContent = `${count} selected`;
    }
    if (this.el.btnFabCatalog) {
      const connected = Boolean(this.catalogState?.connected);
      this.el.btnFabCatalog.textContent = connected ? (this.catalogState.label || "LR / DT") : "LR / DT";
    }
  }

  clearSelection() {
    if (this.selectedPaths.size === 0) return;
    const prev = [...this.selectedPaths];
    this.selectedPaths.clear();
    this._lastSelectedPath = null;
    if (!this.patchCardsInPlace(prev) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  batchMarkSelectedSurvey(kind) {
    const selected = [...this.selectedPaths];
    if (!selected.length) return;
    const paths = this._expandPathsWithPairs(selected);
    const isWinner = kind === "winner";
    const prevWinners = [...this.winnerPaths];
    const prevLosers = [...this.loserPaths];
    for (const p of paths) {
      if (isWinner) {
        this.winnerPaths.add(p);
        this.loserPaths.delete(p);
      } else {
        this.loserPaths.add(p);
        this.winnerPaths.delete(p);
      }
    }
    this.onBatchSurveyOutcome?.({
      winnerPaths: isWinner ? paths : [],
      knockedOutPaths: isWinner ? [] : paths,
    });
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: [...this.winnerPaths], losers: [...this.loserPaths] },
    }).catch((err) => {
      this.setSurveyMarks(prevWinners, prevLosers);
      this.renderStatusBar();
      this._updateToolbarButtons();
      this.showToast(`Failed to save culling marks: ${err?.message || "request failed"}`, "error");
    });
    if (!this.patchCardsInPlace(selected) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
    this.loadFacets();
    this.showToast(
      isWinner
        ? `★ Marked ${selected.length} photo${selected.length === 1 ? "" : "s"} as Winner`
        : `✕ Marked ${selected.length} photo${selected.length === 1 ? "" : "s"} as Rejected`,
      "success"
    );
  }

  async batchRateSelected(rating) {
    if (this._batchRatingBusy) return;
    const paths = [...this.selectedPaths];
    if (!paths.length) return;
    const val = Math.max(0, Math.min(5, Math.round(Number(rating) || 0)));
    this._batchRatingBusy = true;
    try {
      await this.apiFetch("/api/xmp/metadata", {
        method: "POST",
        body: { paths, rating: val },
      });
      this.applyXmpPatch(paths, { rating: val });
      for (const p of paths) {
        this.onQuickXmpSynced?.(p, { rating: val });
      }
      this.loadFacets();
      this.showToast(
        val > 0
          ? `Saved ${val}★ to ${paths.length} photo${paths.length === 1 ? "" : "s"} (.xmp)`
          : `Cleared star rating on ${paths.length} photo${paths.length === 1 ? "" : "s"}`,
        "success"
      );
    } catch (err) {
      this.showToast(`Batch XMP rating failed: ${err.message}`, "error");
    } finally {
      this._batchRatingBusy = false;
    }
  }

  autoTagSelection() {
    const paths = [...this.selectedPaths];
    if (!paths.length) return;
    if (typeof this.onOpenAutoTag === "function") {
      this.onOpenAutoTag(paths);
    } else {
      this.onAutoTag?.(paths[0]);
    }
  }

  _getVisibleOrderedPaths() {
    if (this._virtualGrid?.active) {
      return this.items.map((it) => String(it?.path || "")).filter(Boolean);
    }
    const grid = this.el.grid;
    if (grid) {
      const domPaths = Array.from(grid.querySelectorAll(".lib-card[data-lib-path]"))
        .map((c) => String(c.getAttribute("data-lib-path") || ""))
        .filter(Boolean);
      if (domPaths.length > 0) return domPaths;
    }
    return this.items.map((it) => String(it?.path || "")).filter(Boolean);
  }

  _updateCatalogButton() {
    const btn = this.el.btnSendCatalog;
    if (!btn) return;
    const { connected, label, title } = this.catalogState || {};
    btn.classList.toggle("hidden", !connected);
    const selCount = this.selectedPaths.size;
    btn.textContent = selCount > 0 ? `${label} (${selCount})` : label;
    if (title) btn.title = title;
    btn.disabled = !connected || (selCount === 0 && this.items.length === 0);
  }

  countActiveFilters() {
    const f = this.filters;
    let count = 0;
    if (f.q.trim()) count++;
    if (this._getSelectedRootIds().length > 0) count++;
    if (f.year !== null || f.month !== null) count++;
    if (f.camera) count++;
    if (f.lens) count++;
    if (f.place) count++;
    if (f.person) count++;
    if (f.tag) count++;
    if (f.is_blink) count++;
    if (f.any_smile) count++;
    if (f.any_eye_contact) count++;
    if (f.clutter_type) count++;
    if (f.exposure_status) count++;
    if (f.edited_only) count++;
    if (f.lat_min !== null || f.lat_max !== null || f.lon_min !== null || f.lon_max !== null) count++;
    if (f.media_type) count++;
    if (f.collection_id !== null) count++;
    if (f.min_rating !== null) count++;
    if (f.xmp_label) count++;
    if (f.survey_mark) count++;
    if (f.catalog_status) count++;
    return count;
  }

  _hasActiveFilters() {
    return this.countActiveFilters() > 0;
  }

  hasActiveFilters() {
    return this.countActiveFilters() > 0;
  }

  clearAllFilters() {
    this.filters.q = "";
    this._setSelectedRootIds([]);
    this.filters.year = null;
    this.filters.month = null;
    this.filters.camera = null;
    this.filters.lens = null;
    this.filters.place = null;
    this.filters.person = null;
    this.filters.tag = null;
    this.filters.is_blink = false;
    this.filters.any_smile = false;
    this.filters.any_eye_contact = false;
    this.filters.clutter_type = null;
    this.filters.exposure_status = null;
    this.filters.edited_only = false;
    this.filters.lat_min = null;
    this.filters.lat_max = null;
    this.filters.lon_min = null;
    this.filters.lon_max = null;
    this.filters.region_label = null;
    this.filters.media_type = null;
    this.filters.collection_id = null;
    this.filters.min_rating = null;
    this.filters.xmp_label = null;
    this.filters.survey_mark = null;
    this.filters.catalog_status = null;
    this.filters.offset = 0;
    this.nextCursor = null;
    this.cursorStack = new Map([[0, null]]);
    if (this.el.searchInput) this.el.searchInput.value = "";
    this._renderParsedQueryChips();
    this._updateClearFiltersButton();
    this.refreshAll();
  }

  setViewMode(mode) {
    const next = mode === "map" ? "map" : "grid";
    this.viewMode = next;
    const isMap = next === "map";
    this.el.btnViewGrid?.classList.toggle("active", !isMap);
    this.el.btnViewGrid?.setAttribute("aria-pressed", String(!isMap));
    this.el.btnViewMap?.classList.toggle("active", isMap);
    this.el.btnViewMap?.setAttribute("aria-pressed", String(isMap));
    this.el.grid?.classList.toggle("hidden", isMap);
    this.el.pagination?.classList.toggle("hidden", isMap);
    this.el.mapWrap?.classList.toggle("hidden", !isMap);
    if (isMap) {
      this.mapView.load({
        rootId: this.filters.root_id,
        rootIds: this._getSelectedRootIds(),
        includeOffline: this.filters.include_offline,
      });
    }
  }

  renderTimeline() {
    if (!this.el.timelineWrap) return;
    const gran = this.timeline.granularity;
    const allBuckets = this._getTimelineBuckets();
    const buckets = allBuckets.length > 48 ? allBuckets.slice(-48) : allBuckets;

    const activeDateLabel =
      this.filters.year !== null
        ? this.filters.month !== null
          ? `${MONTH_NAMES[Math.max(0, Math.min(11, Number(this.filters.month) - 1))]} ${this.filters.year}`
          : String(this.filters.year)
        : this.filters.month !== null
          ? `${MONTH_NAMES[Math.max(0, Math.min(11, Number(this.filters.month) - 1))]} (All Years)`
          : "";

    const activeDatePill = activeDateLabel
      ? `<button type="button" class="lib-tl-active-pill" id="btn-lib-tl-clear" title="Clear date filter">${escHtml(activeDateLabel)} &times;</button>`
      : "";

    let chartHtml = "";
    if (!buckets.length) {
      chartHtml = `<div class="lib-timeline-empty">Add &amp; sync folders to populate your visual photo timeline.</div>`;
    } else {
      const maxCount = Math.max(1, ...buckets.map((b) => Number(b.count || 0)));
      const n = buckets.length;
      const labelStep = gran === "month" ? 1 : Math.max(1, Math.ceil(n / 14));
      const showCounts = n <= 16;

      const colsHtml = buckets
        .map((b, i) => {
          const yr = b.year !== null && b.year !== undefined ? Number(b.year) : null;
          const mo = b.month !== null && b.month !== undefined ? Number(b.month) : null;
          const cnt = Number(b.count || 0);
          const isEmpty = cnt <= 0;
          const pct = cnt > 0 ? Math.max(6, Math.round((cnt / maxCount) * 100)) : 0;
          const isActive =
            gran === "year"
              ? this.filters.year !== null && yr !== null && Number(this.filters.year) === yr
              : this.filters.month !== null && mo !== null && Number(this.filters.month) === mo;

          let shortLbl = "";
          let tooltipLbl = "";
          if (gran === "month" && mo >= 1 && mo <= 12) {
            shortLbl = MONTH_NAMES[mo - 1];
            const yrsArr = Array.isArray(b.years) ? b.years : [];
            const yrsSuffix = yrsArr.length ? ` (${yrsArr.join(", ")})` : "";
            tooltipLbl = isEmpty
              ? `${shortLbl}: 0 photos`
              : `${shortLbl} — All Years: ${cnt.toLocaleString()} photo${cnt === 1 ? "" : "s"}${yrsSuffix}`;
          } else {
            shortLbl = String(yr ?? "");
            tooltipLbl = `${shortLbl}: ${cnt.toLocaleString()} photo${cnt === 1 ? "" : "s"} — click to pick month`;
          }
          const showLbl = i % labelStep === 0 || isActive;

          return `
            <button type="button"
                    class="lib-tl-col ${isActive ? "is-active" : ""} ${isEmpty ? "is-empty" : ""}"
                    data-tl-bar="1"
                    data-tl-year="${yr !== null ? yr : ""}"
                    data-tl-month="${mo !== null ? mo : ""}"
                    ${isEmpty ? "disabled" : ""}
                    title="${escHtml(tooltipLbl)}">
              <span class="lib-tl-bar-slot">
                ${showCounts && !isEmpty ? `<span class="lib-tl-count">${cnt.toLocaleString()}</span>` : ""}
                <span class="lib-tl-bar-rect" style="height:${pct}%"></span>
              </span>
              <span class="lib-tl-col-lbl ${showLbl ? "" : "is-hidden-lbl"}">${escHtml(shortLbl)}</span>
            </button>
          `;
        })
        .join("");

      chartHtml = `
        <div class="lib-timeline-chart ${n <= 10 ? "is-sparse" : ""}" role="group" aria-label="Photo timeline histogram">
          ${colsHtml}
        </div>
      `;
    }

    // Month drill-down strip in Years mode whenever a Year is selected and months are available
    let monthDrillHtml = "";
    if (gran === "year" && this.filters.year !== null) {
      const yrMonths = this._getMonthsForYear(this.filters.year);
      if (yrMonths.length > 0) {
        const totalForYear = yrMonths.reduce((acc, m) => acc + Number(m.count || 0), 0);
        const allActive = this.filters.month === null;
        const monthChips = yrMonths
          .map((m) => {
            const moNum = Number(m.month);
            const mName = MONTH_NAMES[Math.max(0, Math.min(11, moNum - 1))] || String(moNum);
            const mCnt = Number(m.count || 0);
            const isActiveMo = Number(this.filters.month) === moNum;
            return `
              <button type="button"
                      class="lib-tl-month-chip ${isActiveMo ? "active" : ""}"
                      data-tl-drill-month="${moNum}"
                      title="${escHtml(mName)} ${this.filters.year}: ${mCnt.toLocaleString()} photo${mCnt === 1 ? "" : "s"}">
                <span>${escHtml(mName)}</span>
                <span class="lib-tl-month-cnt">${mCnt.toLocaleString()}</span>
              </button>
            `;
          })
          .join("");
        monthDrillHtml = `
          <div class="lib-tl-month-drill" role="group" aria-label="Months in ${this.filters.year}">
            <span class="lib-tl-drill-label">${this.filters.year} Months:</span>
            <button type="button" class="lib-tl-month-chip ${allActive ? "active" : ""}" data-tl-drill-month="">
              <span>All</span>
              <span class="lib-tl-month-cnt">${totalForYear.toLocaleString()}</span>
            </button>
            ${monthChips}
          </div>
        `;
      }
    }

    this.el.timelineWrap.innerHTML = `
      <div class="lib-timeline-head">
        <div class="lib-timeline-title-group">
          <span class="lib-timeline-title">Visual Timeline</span>
          ${activeDatePill}
        </div>
        <div class="segmented-control segmented-sm" role="radiogroup" aria-label="Timeline Granularity">
          <button type="button" class="seg-btn ${gran === "month" ? "active" : ""}" data-tl-gran="month" title="Jan–Dec aggregated across all years">Months</button>
          <button type="button" class="seg-btn ${gran === "year" ? "active" : ""}" data-tl-gran="year" title="Photos by year — click a year to filter by month">Years</button>
        </div>
      </div>
      ${chartHtml}
      ${monthDrillHtml}
    `;

    this.el.timelineWrap.querySelectorAll("[data-tl-gran]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextGran = btn.dataset.tlGran === "year" ? "year" : "month";
        if (this.timeline.granularity !== nextGran) {
          this.timeline.granularity = nextGran;
          this.timeline.buckets = this._getTimelineBuckets();
          this.renderTimeline();
        }
      });
    });

    this.el.timelineWrap.querySelector("#btn-lib-tl-clear")?.addEventListener("click", () => {
      this.filters.year = null;
      this.filters.month = null;
      this.filters.offset = 0;
      this.renderTimeline();
      this.renderFacets();
      this.queryItems();
    });

    this.el.timelineWrap.querySelectorAll("[data-tl-bar]").forEach((barEl) => {
      const toggleBar = () => {
        if (barEl.disabled) return;
        const rawYr = barEl.dataset.tlYear;
        const rawMo = barEl.dataset.tlMonth;
        if (this.timeline.granularity === "year") {
          const yr = rawYr !== "" ? Number(rawYr) : null;
          if (yr === null) return;
          const sameYearAll = this.filters.year === yr && this.filters.month === null;
          this.filters.year = sameYearAll ? null : yr;
          this.filters.month = null;
        } else {
          const mo = rawMo !== "" ? Number(rawMo) : null;
          if (mo === null) return;
          const sameAllYearsMo = this.filters.year === null && this.filters.month === mo;
          this.filters.year = null;
          this.filters.month = sameAllYearsMo ? null : mo;
        }
        this.filters.offset = 0;
        this.renderTimeline();
        this.renderFacets();
        this.queryItems();
      };
      barEl.addEventListener("click", toggleBar);
    });

    this.el.timelineWrap.querySelectorAll("[data-tl-drill-month]").forEach((chip) => {
      chip.addEventListener("click", () => {
        const raw = chip.dataset.tlDrillMonth;
        const nextMo = raw === "" ? null : Number(raw);
        this.filters.month = this.filters.month === nextMo && nextMo !== null ? null : nextMo;
        this.filters.offset = 0;
        this.renderTimeline();
        this.renderFacets();
        this.queryItems();
      });
    });
  }

  renderFacets() {
    if (!this.el.facetsSidebar) return;
    const f = this.filters;
    const facets = this.facets || {};
    const culling = facets.culling || facets.counts || {};

    const activeClearHtml = this.hasActiveFilters()
      ? `
        <div class="lib-active-filters-bar">
          <span>Filters active</span>
          <button type="button" class="link-btn" id="btn-lib-clear-filters">Clear All</button>
        </div>
      `
      : "";

    const rootsHtml = this.roots.length
      ? this.roots
          .map((r) => {
            const selRoots = this._getSelectedRootIds();
            const isActive = selRoots.includes(String(r.id));
            const label = r.label || getBasename(r.path);
            const dotCls = r.is_offline ? "is-offline" : "is-online";
            const dotTip = r.is_offline ? "Offline drive / disconnected folder" : "Online";
            return `
              <div class="lib-root-row ${isActive ? "is-active" : ""}" data-lib-root="${escHtml(r.id)}" title="${escHtml(r.path)}">
                <span class="lib-root-dot ${dotCls}" title="${dotTip}"></span>
                <span class="lib-root-name">${escHtml(label)}</span>
                <span class="lib-root-count">${Number(r.item_count || 0).toLocaleString()}</span>
                <button type="button" class="lib-root-remove" data-lib-root-remove="${escHtml(r.id)}" data-lib-root-label="${escHtml(label)}" title="Remove folder from Library index (files untouched)" aria-label="Remove ${escHtml(label)}">&times;</button>
              </div>
            `;
          })
          .join("")
      : `<div class="lib-facet-empty">No folders indexed yet. Click <strong>+ Add Folder</strong>.</div>`;

    const buildFacetGroup = (title, key, list) => {
      let arr = Array.isArray(list) ? list : [];
      if (key === "tag") {
        const seenLeaves = new Set();
        arr = arr.filter((entry) => {
          const raw = String(entry?.value ?? "").trim();
          if (!raw || isNoiseTag(raw)) return false;
          const leafKey = formatLeafTag(raw).toLowerCase();
          if (seenLeaves.has(leafKey) && f.tag !== raw) return false;
          seenLeaves.add(leafKey);
          return true;
        });
      }
      arr = arr.slice(0, 12);
      if (!arr.length) return "";
      const chips = arr
        .map((entry) => {
          const val = String(entry?.value ?? "").trim();
          const cnt = Number(entry?.count ?? 0);
          if (!val) return "";
          const active = f[key] === val;
          const displayLabel = key === "tag" ? `#${formatLeafTag(val)}` : val;
          return `
            <button type="button"
                    class="lib-facet-chip ${active ? "active" : ""}"
                    data-facet-key="${escHtml(key)}"
                    data-facet-val="${escHtml(val)}"
                    title="${escHtml(val)} (${cnt.toLocaleString()})">
              <span class="lib-facet-chip-text">${escHtml(displayLabel)}</span>
              <span class="lib-facet-chip-count">${cnt.toLocaleString()}</span>
            </button>
          `;
        })
        .join("");
      return `
        <section class="lib-facet-section">
          <h4 class="lib-facet-title">${escHtml(title)}</h4>
          <div class="lib-facet-chips">${chips}</div>
        </section>
      `;
    };

    const winnersCount = Math.max(Number(culling.winners_count ?? 0), this.winnerPaths?.size || 0);
    const cullingChips = [
      { key: "winners", label: "★ Winners", count: winnersCount, active: f.survey_mark === "winner", isWinners: true },
      { key: "edited_only", label: "Edited", count: Number(culling.edited ?? 0), active: f.edited_only },
      { key: "any_smile", label: "Smiling", count: Number(culling.smiling ?? 0), active: f.any_smile },
      { key: "any_eye_contact", label: "Eye Contact", count: Number(culling.eye_contact ?? 0), active: f.any_eye_contact },
      { key: "is_blink", label: "Blinks", count: Number(culling.blinks ?? 0), active: f.is_blink },
      { key: "clutter_type", label: "Clutter", count: Number(culling.clutter ?? 0), active: Boolean(f.clutter_type) },
    ]
      .filter((c) => c.count > 0 || c.active)
      .map((c) => {
        let cls = `lib-facet-chip ${c.active ? "active" : ""}`;
        if (c.isWinners) {
          cls = c.active
            ? "lib-facet-chip badge-winner active"
            : "lib-facet-chip lib-tl-active-pill is-highlights";
        }
        const labelHtml = c.isWinners ? "&#9733; Winners" : c.label;
        return `
          <button type="button" class="${cls}" data-cull-toggle="${c.key}" aria-pressed="${c.active ? "true" : "false"}">
            <span class="lib-facet-chip-text">${labelHtml}</span>
            <span class="lib-facet-chip-count">${c.count.toLocaleString()}</span>
          </button>
        `;
      })
      .join("");

    const totalItemsStat = Number(this.stats?.total_items ?? culling.total ?? 0);
    const offlineCountStat = Number(this.stats?.offline_items ?? culling.offline ?? 0);

    const albumsHtml = this.collections.length
      ? this.collections
          .map((c) => {
            const isActive = f.collection_id !== null && String(f.collection_id) === String(c.id);
            const isSmart = String(c.kind || "").toLowerCase() === "smart";
            const icon = isSmart ? "&#9733;" : "&#9636;";
            const cntHtml = !isSmart ? `<span class="lib-root-count">${Number(c.item_count || 0).toLocaleString()}</span>` : `<span class="lib-root-count">Smart</span>`;
            let albumTip = `${c.name} (${isSmart ? "Smart Album" : "Manual Album"})`;
            if (isSmart && c.query && typeof c.query === "object") {
              const ruleParts = [];
              for (const [rk, rv] of Object.entries(c.query)) {
                if (rk === "root_id" && Array.isArray(c.query.root_ids) && c.query.root_ids.length) continue;
                if (rk === "root_ids" && Array.isArray(rv)) ruleParts.push(`Folders (${rv.length})`);
                else if (rk === "survey_mark" && rv === "winner") ruleParts.push("★ Winners");
                else if (rk === "edited_only" && rv) ruleParts.push("Edited");
                else if (rk === "semantic" && rv) ruleParts.push("AI Search");
                else if (rk === "min_rating") ruleParts.push(`${rv}★+`);
                else if (rk === "catalog_status" && rv) {
                  const catRuleLabels = {
                    in_catalog: "In Catalog",
                    untracked: "Not in Catalog",
                    catalog_edited: "Catalog Edited",
                    catalog_rejected: "Catalog Rejected",
                  };
                  ruleParts.push(catRuleLabels[rv] || `catalog=${rv}`);
                }
                else ruleParts.push(`${rk}=${rv}`);
              }
              const ruleText = ruleParts.length ? ruleParts.join(" · ") : "All Library photos";
              albumTip = `${c.name} (Smart Album)\nRules: ${ruleText}\nClick to apply · Right-click for Export / Survey`;
            }
            return `
              <div class="lib-root-row lib-album-row ${isActive ? "is-active" : ""}" data-lib-collection="${escHtml(c.id)}" title="${escHtml(albumTip)}">
                <span class="lib-album-icon">${icon}</span>
                <span class="lib-root-name">${escHtml(c.name)}</span>
                ${cntHtml}
                <button type="button" class="lib-root-remove" data-lib-collection-del="${escHtml(c.id)}" data-lib-collection-name="${escHtml(c.name)}" title="Delete album" aria-label="Delete ${escHtml(c.name)}">&times;</button>
              </div>
            `;
          })
          .join("")
      : `<div class="lib-facet-empty">No albums yet. Create one or save a Smart Album.</div>`;

    const ratingPillsHtml = [
      { val: 3, label: "3★+" },
      { val: 4, label: "4★+" },
      { val: 5, label: "5★" },
    ]
      .map(
        (r) =>
          `<button type="button" class="lib-facet-chip ${Number(f.min_rating) === r.val ? "active" : ""}" data-lib-min-rating="${r.val}">${r.label}</button>`
      )
      .join("");

    const labelDotsHtml = [
      { val: "Red", cls: "is-red" },
      { val: "Yellow", cls: "is-yellow" },
      { val: "Green", cls: "is-green" },
      { val: "Blue", cls: "is-blue" },
      { val: "Purple", cls: "is-purple" },
    ]
      .map(
        (l) =>
          `<button type="button" class="lib-color-filter-btn ${f.xmp_label === l.val ? "active" : ""}" data-lib-xmp-label="${l.val}" title="Filter by ${l.val} label" aria-label="${l.val} label"><span class="lib-color-dot ${l.cls}"></span></button>`
      )
      .join("");

    const mediaTypeChipsHtml = [
      { val: "", label: "All Media" },
      { val: "image", label: "Photos" },
      { val: "video", label: "Videos" },
    ]
      .map((m) => {
        const active = (f.media_type || "") === m.val;
        return `<button type="button" class="lib-facet-chip ${active ? "active" : ""}" data-lib-media-type="${m.val}">${m.label}</button>`;
      })
      .join("");

    const catInfo = facets.catalog && typeof facets.catalog === "object" ? facets.catalog : null;
    let catalogSectionHtml = "";
    if (catInfo?.connected) {
      const catTitle = catInfo.provider === "darktable" ? "darktable Catalog" : "Lightroom Catalog";
      const inCatCount = Number(catInfo.in_catalog ?? 0);
      const untrackedCount = Number(catInfo.untracked ?? 0);
      const catEditedCount = Number(catInfo.catalog_edited ?? 0);
      const catRejectedCount = Number(catInfo.catalog_rejected ?? 0);
      const catChips = [
        { key: "in_catalog", label: "In Catalog", count: inCatCount, always: true },
        { key: "untracked", label: "Not in Catalog", count: untrackedCount, always: true },
        { key: "catalog_edited", label: "Catalog Edited", count: catEditedCount, always: false },
        { key: "catalog_rejected", label: "Catalog Rejected", count: catRejectedCount, always: false },
      ]
        .filter((c) => c.always || c.count > 0 || f.catalog_status === c.key)
        .map((c) => {
          const active = f.catalog_status === c.key;
          return `
            <button type="button"
                    class="lib-facet-chip ${active ? "active" : ""}"
                    data-lib-catalog-status="${c.key}"
                    aria-pressed="${active ? "true" : "false"}"
                    title="${escHtml(c.label)} (${c.count.toLocaleString()})">
              <span class="lib-facet-chip-text">${escHtml(c.label)}</span>
              <span class="lib-facet-chip-count">${c.count.toLocaleString()}</span>
            </button>
          `;
        })
        .join("");
      catalogSectionHtml = `
        <section class="lib-facet-section">
          <h4 class="lib-facet-title">${escHtml(catTitle)}</h4>
          <div class="lib-facet-chips">${catChips}</div>
        </section>
      `;
    }

    const exposureChipsHtml = [
      { val: "overexposed", label: "Overexposed" },
      { val: "underexposed", label: "Underexposed" },
      { val: "backlit", label: "Backlit" },
    ]
      .map((ex) => {
        const active = f.exposure_status === ex.val;
        return `<button type="button" class="lib-facet-chip ${active ? "active" : ""}" data-lib-exposure="${ex.val}">${ex.label}</button>`;
      })
      .join("");

    this.el.facetsSidebar.innerHTML = `
      ${activeClearHtml}
      <section class="lib-facet-section">
        <h4 class="lib-facet-title">Library Folders <span class="lib-facet-sub">(${totalItemsStat.toLocaleString()})</span></h4>
        <div class="lib-roots-list">${rootsHtml}</div>
        <label class="lib-offline-toggle" for="chk-lib-include-offline">
          <input type="checkbox" id="chk-lib-include-offline" class="file-checkbox" ${f.include_offline ? "checked" : ""} />
          <span>Include Offline${offlineCountStat > 0 ? ` (${offlineCountStat.toLocaleString()})` : ""}</span>
        </label>
      </section>
      <section class="lib-facet-section">
        <h4 class="lib-facet-title">Media Type</h4>
        <div class="lib-facet-chips">${mediaTypeChipsHtml}</div>
      </section>
      <section class="lib-facet-section">
        <div class="lib-facet-head-row">
          <h4 class="lib-facet-title">Albums &amp; Smart Albums</h4>
          <div class="lib-album-head-btns">
            <button type="button" class="link-btn" id="btn-lib-new-album" title="Create a manual album from selected photos">+ Album</button>
            <span class="lib-smart-help-wrap">
              <button type="button" class="link-btn" id="btn-lib-save-smart">Save Smart</button>
              <span class="lib-smart-help-card" role="tooltip">
                <strong>How Smart Albums work</strong>
                <span>1. Set any filters first (search, AI Search, ★ Winners, rating, folders, year…).</span>
                <span>2. Click <b>Save Smart</b> to save those filters as a live rule.</span>
                <span>3. New matching photos appear automatically. <em>Tip:</em> click <b>Clear All</b> before opening a Smart Album to view it alone.</span>
              </span>
            </span>
          </div>
        </div>
        <div class="lib-roots-list">${albumsHtml}</div>
      </section>
      <section class="lib-facet-section">
        <h4 class="lib-facet-title">Rating &amp; Color Label</h4>
        <div class="lib-rating-pills">${ratingPillsHtml}</div>
        <div class="lib-color-dots-row">${labelDotsHtml}</div>
      </section>
      ${catalogSectionHtml}
      ${
        cullingChips
          ? `
            <section class="lib-facet-section">
              <h4 class="lib-facet-title">Smart Culling</h4>
              <div class="lib-facet-chips">${cullingChips}</div>
            </section>
          `
          : ""
      }
      <section class="lib-facet-section">
        <h4 class="lib-facet-title">Exposure</h4>
        <div class="lib-facet-chips">${exposureChipsHtml}</div>
      </section>
      ${buildFacetGroup("People", "person", facets.people)}
      ${buildFacetGroup("Places", "place", facets.places)}
      ${buildFacetGroup("Cameras", "camera", facets.cameras)}
      ${buildFacetGroup("Lenses", "lens", facets.lenses)}
      ${buildFacetGroup("Tags", "tag", facets.tags)}
    `;

    this.el.facetsSidebar.querySelector("#btn-lib-clear-filters")?.addEventListener("click", () => {
      this.clearAllFilters();
    });

    this.el.facetsSidebar.querySelector("#btn-lib-new-album")?.addEventListener("click", () => {
      this.onOpenAlbumModal?.({ mode: "manual", paths: [...this.selectedPaths] });
    });

    this.el.facetsSidebar.querySelector("#btn-lib-save-smart")?.addEventListener("click", () => {
      this.onOpenAlbumModal?.({ mode: "smart", query: this.getActiveQuerySnapshot() });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-collection]").forEach((row) => {
      row.addEventListener("click", (e) => {
        const delBtn = e.target.closest("[data-lib-collection-del]");
        if (delBtn) {
          e.stopPropagation();
          this.deleteCollection(delBtn.dataset.libCollectionDel, delBtn.dataset.libCollectionName || "album");
          return;
        }
        const cid = row.dataset.libCollection;
        this.filters.collection_id = String(this.filters.collection_id) === String(cid) ? null : cid;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const cid = row.dataset.libCollection;
        const col = this.collections.find((c) => String(c.id) === String(cid));
        if (!col) return;
        this._showSidebarContextMenu(e.clientX, e.clientY, [
          {
            label: "Export HTML Gallery / Sheet…",
            run: () =>
              this.onOpenGalleryExport?.({
                collectionId: col.id,
                collectionName: col.name,
                scope: "collection",
                defaultTitle: col.name,
              }),
          },
          {
            label: "Open Album in Survey View…",
            run: async () => {
              try {
                const res = await this.apiFetch(
                  `/api/library/query?collection_id=${encodeURIComponent(col.id)}&limit=200`
                );
                const paths = (res?.items || [])
                  .filter((it) => it?.path && !it.is_offline && String(it.media_type || "image").toLowerCase() !== "video")
                  .map((it) => it.path);
                if (!paths.length) {
                  this.showToast("No online photos in this album for Survey.", "info");
                  return;
                }
                this.onOpenSurvey?.(paths, `Album: ${col.name}`);
              } catch (err) {
                this.showToast(`Could not open album in Survey: ${err.message}`, "error");
              }
            },
          },
          {
            label: "Open Album in Photobook…",
            run: () => this.onOpenPhotobook?.({ paths: [], collectionId: col.id }),
          },
          { sep: true },
          {
            label: "Delete Album…",
            run: () => this.deleteCollection(col.id, col.name || "album"),
          },
        ]);
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-min-rating]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = Number(btn.dataset.libMinRating);
        this.filters.min_rating = this.filters.min_rating === val ? null : val;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-media-type]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.libMediaType || null;
        this.filters.media_type = val;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-exposure]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.libExposure || null;
        this.filters.exposure_status = this.filters.exposure_status === val ? null : val;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-xmp-label]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.libXmpLabel;
        this.filters.xmp_label = this.filters.xmp_label === val ? null : val;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this.el.facetsSidebar.querySelector("#chk-lib-include-offline")?.addEventListener("change", (e) => {
      this.filters.include_offline = Boolean(e.target.checked);
      this.filters.offset = 0;
      this._persistSetting({ library_include_offline: this.filters.include_offline });
      this.loadTimeline();
      this.loadFacets();
      this.queryItems();
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-root]").forEach((row) => {
      row.addEventListener("click", (e) => {
        const rmBtn = e.target.closest("[data-lib-root-remove]");
        if (rmBtn) {
          e.stopPropagation();
          this.removeRootFolder(rmBtn.dataset.libRootRemove, rmBtn.dataset.libRootLabel || "folder");
          return;
        }
        const rid = String(row.dataset.libRoot || "");
        const cur = this._getSelectedRootIds();
        const next = cur.includes(rid) ? cur.filter((id) => id !== rid) : [...cur, rid];
        this._setSelectedRootIds(next);
        this.filters.offset = 0;
        this.loadTimeline();
        this.loadFacets();
        this.queryItems();
        if (this.viewMode === "map" && this.mapView) {
          this.mapView.load({
            rootId: this.filters.root_id,
            rootIds: this._getSelectedRootIds(),
            includeOffline: this.filters.include_offline,
          });
        }
      });
      row.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        const rid = String(row.dataset.libRoot || "");
        const root = this.roots.find((r) => String(r.id) === rid);
        if (!root) return;
        const label = root.label || getBasename(root.path);
        const isOffline = Boolean(root.is_offline);
        this._showSidebarContextMenu(e.clientX, e.clientY, [
          {
            label: "Open Folder in Explorer",
            disabled: isOffline,
            run: async () => {
              try {
                await this.apiFetch("/api/actions/open", {
                  method: "POST",
                  body: { path: root.path, target: "folder" },
                });
              } catch (err) {
                this.showToast(`Could not open folder: ${err.message}`, "error");
              }
            },
          },
          {
            label: "Sync Library Folders",
            disabled: this.syncRunning,
            run: () => this.startSync(),
          },
          {
            label: "Check in Session Mode",
            disabled: isOffline,
            run: () => this.onSendToSession?.([root.path]),
          },
          { sep: true },
          {
            label: "Remove from Library Index…",
            run: () => this.removeRootFolder(root.id, label),
          },
        ]);
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-lib-catalog-status]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const val = btn.dataset.libCatalogStatus || null;
        this.filters.catalog_status = this.filters.catalog_status === val ? null : val;
        this.filters.offset = 0;
        this.renderFacets();
        if (this.stackMode) {
          this.queryStacks();
        } else {
          this.queryItems();
        }
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-cull-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.cullToggle;
        if (key === "winners") {
          this.filters.survey_mark = this.filters.survey_mark === "winner" ? null : "winner";
        } else if (key === "clutter_type") {
          this.filters.clutter_type = this.filters.clutter_type ? null : "any";
        } else if (key in this.filters) {
          this.filters[key] = !this.filters[key];
        }
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this.el.facetsSidebar.querySelectorAll("[data-facet-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.facetKey;
        const val = btn.dataset.facetVal;
        if (!key) return;
        this.filters[key] = this.filters[key] === val ? null : val;
        this.filters.offset = 0;
        this.renderFacets();
        this.queryItems();
      });
    });

    this._updateClearFiltersButton();
  }

  renderStatusBar() {
    if (!this.el.statusBar) return;
    const start = this.total > 0 ? this.filters.offset + 1 : 0;
    const end = Math.min(this.total, this.filters.offset + this.items.length);
    const tookStr = `${Math.round(this.tookMs)} ms`;
    const clipBadge = this.semanticUsed
      ? `<span class="pill pill-sim" title="Photos ranked by local AI visual content match (CLIP / SigLIP 2)">AI Search</span>`
      : "";
    const sourcesHtml =
      !this.highlightsMode && this.parsedSources.length > 0
        ? this.parsedSources
            .map(
              (src) =>
                `<span class="pill lib-source-pill" title="${escHtml(this.parsedSummary || `Matched via ${src}`)}">${escHtml(src)}</span>`
            )
            .join("")
        : "";
    const highlightsBadge = this.highlightsMode
      ? `<button type="button" class="lib-tl-active-pill is-highlights" id="btn-lib-exit-highlights" title="Exit Smart Highlights and return to normal Library view">&#9733; Highlights (${Number(this.highlightsMode.total || 0).toLocaleString()} / ${Number(this.highlightsMode.candidateCount || 0).toLocaleString()}) &times;</button>`
      : "";
    const regionBadge = this.filters.region_label
      ? `<button type="button" class="lib-tl-active-pill" id="btn-lib-clear-region" title="Clear World Map region filter">Map: ${escHtml(this.filters.region_label)} &times;</button>`
      : "";
    const thenNowBtn =
      !this.timeTravel && this.regionCenter
        ? `<button type="button" class="btn btn-accent-soft btn-xs" id="btn-lib-spot-timetravel" title="Compare photos taken at this exact spot across different years &amp; seasons">Then &amp; Now</button>`
        : "";
    const timeTravelBadge = this.timeTravel
      ? `<button type="button" class="lib-tl-active-pill is-timetravel" id="btn-lib-exit-timetravel" title="Exit Time Travel view and return to Library">${escHtml(this.timeTravel.title)} (${Number(this.timeTravel.totalPhotos || 0).toLocaleString()} photos) &times;</button>`
      : "";
    const selCount = this.selectedPaths.size;
    const winnersCount = Math.max(Number(this.facets?.culling?.winners_count ?? 0), this.winnerPaths.size);
    const isWinnerFilter = this.filters.survey_mark === "winner";
    const filterWinnersBtn =
      winnersCount > 0 || isWinnerFilter
        ? `<button type="button" class="btn btn-xs ${isWinnerFilter ? "badge-winner active" : "btn-accent-soft"}" id="lib-btn-filter-winners" aria-pressed="${isWinnerFilter ? "true" : "false"}" title="Toggle Library filter to show only saved Knockout Survey &amp; VLM Compare winners">&#9733; ${winnersCount.toLocaleString()} Winners</button>`
        : "";
    const surveyMarkCount = this.winnerPaths.size + this.loserPaths.size;
    const clearSurveyBtn =
      surveyMarkCount > 0
        ? `<button type="button" class="btn btn-ghost btn-xs" id="btn-lib-clear-survey" title="Clear saved Knockout Survey winner &amp; knocked-out marks across Session and Library">Clear Survey Marks (${this.winnerPaths.size}W / ${this.loserPaths.size}R)</button>`
        : "";
    const comparePairBtn =
      selCount === 2
        ? `<button type="button" class="btn btn-accent-soft btn-xs" id="lib-btn-compare-pair" title="Compare the 2 selected photos side-by-side in A/B Compare Inspector">Compare A/B</button>`
        : "";

    this.el.statusBar.innerHTML = `
      <div class="lib-status-left">
        <span>Showing <strong>${start.toLocaleString()}&ndash;${end.toLocaleString()}</strong> of <strong>${this.total.toLocaleString()}</strong> &middot; ${escHtml(tookStr)}</span>
        ${highlightsBadge}
        ${sourcesHtml || clipBadge}
        ${timeTravelBadge}
        ${regionBadge}
        ${thenNowBtn}
      </div>
      <div class="lib-status-right">
        ${filterWinnersBtn}
        ${clearSurveyBtn}
        ${comparePairBtn}
        <span class="selection-pill ${selCount > 0 ? "has-selection" : ""}">${selCount.toLocaleString()} selected</span>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-select-page" ${this.items.length === 0 ? "disabled" : ""}>Select Page</button>
        <button type="button" class="btn btn-ghost btn-xs" id="btn-lib-clear-sel" ${selCount === 0 ? "disabled" : ""}>Clear Selection</button>
      </div>
    `;

    this.el.statusBar.querySelector("#lib-btn-compare-pair")?.addEventListener("click", () => {
      if (this.selectedPaths.size !== 2) return;
      this.onComparePair?.([...this.selectedPaths]);
    });

    this.el.statusBar.querySelector("#btn-lib-exit-highlights")?.addEventListener("click", () => {
      this.highlightsMode = null;
      this.queryItems();
    });

    this.el.statusBar.querySelector("#btn-lib-clear-region")?.addEventListener("click", () => {
      this.filters.lat_min = null;
      this.filters.lat_max = null;
      this.filters.lon_min = null;
      this.filters.lon_max = null;
      this.filters.region_label = null;
      this.regionCenter = null;
      this.filters.offset = 0;
      this.renderFacets();
      this.queryItems();
    });

    this.el.statusBar.querySelector("#btn-lib-spot-timetravel")?.addEventListener("click", () => {
      if (this.regionCenter) {
        this.openLocationTimeTravel(this.regionCenter.lat, this.regionCenter.lon, this.regionCenter.label);
      }
    });

    this.el.statusBar.querySelector("#btn-lib-exit-timetravel")?.addEventListener("click", () => {
      this.timeTravel = null;
      this.queryItems();
    });

    this.el.statusBar.querySelector("#btn-lib-select-page")?.addEventListener("click", () => {
      const changed = [];
      for (const it of this.items) {
        if (it?.path && !this.selectedPaths.has(it.path)) {
          this.selectedPaths.add(it.path);
          changed.push(it.path);
        }
      }
      if (changed.length && !this.patchCardsInPlace(changed) && !this._hasPendingGridChunks()) {
        this.renderGrid();
      }
      this.renderStatusBar();
      this._updateToolbarButtons();
    });

    this.el.statusBar.querySelector("#btn-lib-clear-sel")?.addEventListener("click", () => {
      const prev = [...this.selectedPaths];
      this.selectedPaths.clear();
      if (prev.length && !this.patchCardsInPlace(prev) && !this._hasPendingGridChunks()) {
        this.renderGrid();
      }
      this.renderStatusBar();
      this._updateToolbarButtons();
    });

    this.el.statusBar.querySelector("#lib-btn-filter-winners")?.addEventListener("click", () => {
      this.filters.survey_mark = this.filters.survey_mark === "winner" ? null : "winner";
      this.filters.offset = 0;
      this.renderFacets();
      this.queryItems();
    });

    this.el.statusBar.querySelector("#btn-lib-clear-survey")?.addEventListener("click", () => {
      const hadSurveyFilter = Boolean(this.filters.survey_mark);
      if (hadSurveyFilter) {
        this.filters.survey_mark = null;
        this.filters.offset = 0;
      }
      if (this.facets?.culling) {
        this.facets.culling.winners_count = 0;
        this.facets.culling.losers_count = 0;
      }
      if (this.onClearSurveyMarks) {
        this.onClearSurveyMarks();
        this.renderFacets();
        if (hadSurveyFilter) {
          this.queryItems();
        }
      } else {
        const prevMarks = [...this.winnerPaths, ...this.loserPaths];
        this.winnerPaths.clear();
        this.loserPaths.clear();
        this.renderFacets();
        if (prevMarks.length && !this.patchCardsInPlace(prevMarks) && !this._hasPendingGridChunks()) {
          this.renderGrid();
        }
        this.renderStatusBar();
        if (hadSurveyFilter) {
          this.queryItems();
        }
      }
    });
  }

  _renderSingleCardHtml(item, idx, stackMeta = null) {
        const path = String(item.path || "");
        const name = item.name || getBasename(path);
        const isSelected = this.selectedPaths.has(path);
        const isFocused = this.focusedPath === path;
        const isWinner = this.winnerPaths.has(path);
        const isLoser = this.loserPaths.has(path);
        const thumbUrl = item.is_offline
          ? this._withPreviewRev(`/api/thumbnail?path=${encodeURIComponent(path)}&size=360`)
          : this._withPreviewRev(`/api/survey/tile?path=${encodeURIComponent(path)}&size=360`);
        const dateStr = formatShortDate(item);

        const pills = [];
        if (stackMeta && stackMeta.kind === "collapsed") {
          const avgPct = Math.round(Number(stackMeta.avgSim || 0) * 100);
          pills.push(
            `<button type="button" class="grid-card-pill lib-stack-badge" data-stack-toggle="${escHtml(stackMeta.stackId)}" title="${stackMeta.count} similar photos (avg ${avgPct}%) — Click to expand">&#128218; ${stackMeta.count}</button>`
          );
          if (stackMeta.selectedInStack > 0) {
            pills.push(
              `<span class="grid-card-pill is-highlight" title="${stackMeta.selectedInStack} of ${stackMeta.count} photos selected in stack">${stackMeta.selectedInStack}/${stackMeta.count} &#10003;</span>`
            );
          }
        } else if (stackMeta && stackMeta.kind === "expanded_member" && stackMeta.isCover) {
          pills.push(`<span class="grid-card-pill is-highlight" title="Cover photo for this stack">Cover</span>`);
        }
        if (item.evolution_year) {
          const yrCnt = Number(item.year_photo_count || 1);
          pills.push(`<span class="grid-card-pill is-highlight" title="Yearly Evolution: best of ${yrCnt} photo(s) in ${item.evolution_year}">${escHtml(String(item.evolution_year))}</span>`);
        } else if (item.time_travel_bucket) {
          const bCnt = Number(item.bucket_photo_count || 1);
          pills.push(`<span class="grid-card-pill is-highlight" title="Then &amp; Now (${bCnt} photo(s), ${item.distance_m ?? 0} m away)">${escHtml(item.time_travel_bucket)}</span>`);
        }
        if (isWinner) {
          pills.push(`<button type="button" class="grid-card-pill is-winner-pill is-winner-toggle" data-lib-unmark-winner="${escHtml(path)}" title="Click to remove ★ Winner">&#9733; WINNER &times;</button>`);
        } else if (isLoser) {
          pills.push(`<button type="button" class="grid-card-pill is-loser-pill is-winner-toggle" data-lib-unmark-loser="${escHtml(path)}" title="Click to remove Rejected">Rejected &times;</button>`);
        }
        if (item.is_offline) {
          pills.push(`<span class="grid-card-pill is-blink" title="Offline drive — cached preview">Offline</span>`);
        }
        if (item.is_raw_jpeg_pair) {
          pills.push(
            `<span class="grid-card-pill lib-pill lib-pill-pair" title="Paired with ${escHtml(item.paired_filename || "JPEG")} (actions sync both files)">RAW+JPG</span>`
          );
        }
        if (typeof item.semantic_score === "number" && Number.isFinite(item.semantic_score) && item.semantic_score > 0) {
          pills.push(`<span class="grid-card-pill is-sim" title="AI visual content match score for your search query">AI ${Math.round(item.semantic_score * 100)}%</span>`);
        }
        if (typeof item.sharpness === "number" && item.sharpness > 0) {
          pills.push(`<span class="grid-card-pill" title="Sharpness">S:${Math.round(item.sharpness)}</span>`);
        }
        if (typeof item.quality_score === "number" && item.quality_score > 0) {
          pills.push(`<span class="grid-card-pill is-highlight" title="Quality Score">Q${Math.round(item.quality_score)}</span>`);
        }
        if (typeof item.aesthetic_score === "number" && Number.isFinite(item.aesthetic_score) && item.aesthetic_score > 0) {
          const aes = Math.round(item.aesthetic_score);
          pills.push(`<span class="grid-card-pill is-aesthetic-pill" title="Glass-Box Aesthetic Score: ${aes}/100">A${aes}</span>`);
        }
        if (typeof item.taste_score === "number" && Number.isFinite(item.taste_score) && item.taste_score > 0) {
          const taste = Math.round(item.taste_score);
          pills.push(`<span class="grid-card-pill is-taste-pill" title="Personal Taste Match: ${taste}/100">T${taste}</span>`);
        }
        const firstPerson = Array.isArray(item.people_names) && item.people_names.length
          ? item.people_names[0]
          : Array.isArray(item.people) && item.people.length
            ? item.people[0]?.name
            : "";
        if (firstPerson) {
          pills.push(`<span class="grid-card-pill is-person" title="Person: ${escHtml(firstPerson)}">${escHtml(firstPerson)}</span>`);
        }
        const rawTags = Array.isArray(item.xmp_tags)
          ? item.xmp_tags
          : Array.isArray(item.tags)
            ? item.tags
            : [];
        const cleanTags = rawTags.filter((t) => !isNoiseTag(t));
        const firstTag = cleanTags.length ? cleanTags[0] : "";
        if (firstTag) {
          pills.push(`<span class="grid-card-pill" title="Tag: ${escHtml(firstTag)}">#${escHtml(formatLeafTag(firstTag))}</span>`);
        }
        const ratingVal = Number(item.xmp_rating || 0);
        if (ratingVal > 0) {
          const stars = "★".repeat(Math.min(5, Math.round(ratingVal)));
          pills.push(`<span class="grid-card-pill is-rating-pill" title="XMP Rating: ${ratingVal} star(s)">${stars}</span>`);
        }
        const xmpLbl = String(item.xmp_label || "").trim().toLowerCase();
        if (["red", "yellow", "green", "blue", "purple"].includes(xmpLbl)) {
          pills.push(`<span class="grid-card-pill is-color-label-pill" title="Color Label: ${escHtml(item.xmp_label)}"><span class="lib-color-dot is-${xmpLbl}"></span></span>`);
        }
        const devInfo = resolveDevelopInfo(item, this._exifCache.get(path) || null);
        if (devInfo.isEdited) {
          const editCls =
            devInfo.variantClass === "is-xmp-edited"
              ? "grid-card-pill is-lr is-lr-edited is-xmp-edited"
              : "grid-card-pill is-lr is-lr-edited";
          pills.push(`<span class="${editCls}" title="${escHtml(devInfo.editSource)}">${escHtml(devInfo.label)}</span>`);
        }
        if (devInfo.isPick) {
          const pickLbl = devInfo.isDarktable ? "DT Pick" : "LR Pick";
          const pickTitle = devInfo.isDarktable ? "darktable Pick Flag" : "Lightroom Classic Pick Flag";
          pills.push(`<span class="grid-card-pill is-lr is-lr-pick" title="${escHtml(pickTitle)}">${escHtml(pickLbl)}</span>`);
        }
        const ocrPreview = String(item.ocr_text || "").trim();
        if (ocrPreview.length > 0) {
          const snippet = ocrPreview.length > 140 ? `${ocrPreview.slice(0, 140)}…` : ocrPreview;
          pills.push(`<span class="grid-card-pill is-ocr-pill" title="OCR Text: ${escHtml(snippet)}">TXT</span>`);
        }
        const isVideo = String(item.media_type || "").toLowerCase() === "video";
        if (isVideo) {
          pills.push(`<span class="grid-card-pill" title="Video file">VIDEO</span>`);
          if (typeof item.matched_timestamp_sec === "number" && Number.isFinite(item.matched_timestamp_sec)) {
            const tsLbl = formatTimestampSec(item.matched_timestamp_sec);
            pills.push(`<span class="grid-card-pill is-video-ts-pill" title="Matched video scene at ${escHtml(tsLbl)} — double-click to play">@ ${escHtml(tsLbl)}</span>`);
          }
        }

        const subParts = [
          dateStr,
          item.camera || item.camera_model || "",
          item.place_tag || item.place_name || "",
        ].filter(Boolean);

        const ratingNum = Number(item.xmp_rating || 0);
        const curLabel = String(item.xmp_label || "").trim().toLowerCase();
        const starBtnsHtml = [1, 2, 3, 4, 5]
          .map(
            (s) =>
              `<button type="button" class="lib-q-star ${ratingNum >= s ? "is-on" : ""}" data-lib-quick-star="${s}" title="Set ${s}★ (click active to clear)">&#9733;</button>`
          )
          .join("");
        const colorDotsHtml = [
          ["Red", "#ef4444"],
          ["Yellow", "#eab308"],
          ["Green", "#22c55e"],
          ["Blue", "#3b82f6"],
          ["Purple", "#a855f7"],
        ]
          .map(
            ([lbl, hex]) =>
              `<button type="button" class="lib-q-dot lib-q-dot-${lbl.toLowerCase()} ${curLabel === lbl.toLowerCase() ? "is-on" : ""}" data-lib-quick-label="${lbl}" title="Label: ${lbl} (click active to clear)" aria-label="${lbl} label"></button>`
          )
          .join("");
        const stackExtraCls =
          stackMeta && stackMeta.kind === "collapsed"
            ? "lib-stack-card"
            : stackMeta && stackMeta.kind === "expanded_member"
              ? "lib-stack-member-card"
              : "";
        const stackAttrs =
          stackMeta && stackMeta.kind === "collapsed"
            ? `data-stack-id="${escHtml(stackMeta.stackId)}"`
            : stackMeta && stackMeta.kind === "expanded_member"
              ? `data-stack-member-of="${escHtml(stackMeta.stackId)}"`
              : "";
        const stackMemberActionsHtml =
          stackMeta && stackMeta.kind === "expanded_member"
            ? `<div class="lib-stack-member-actions">
                ${
                  !stackMeta.isCover
                    ? `<button type="button" class="lib-stack-member-btn lib-stack-member-cover" data-stack-pin-cover="${escHtml(stackMeta.stackId)}" data-stack-cover-path="${escHtml(path)}" title="Set as stack cover photo">&#9733; Set as Cover</button>`
                    : ""
                }
                <button type="button" class="lib-stack-member-btn lib-stack-member-unstack" data-stack-unstack="${escHtml(stackMeta.stackId)}" data-stack-unstack-path="${escHtml(path)}" title="${stackMeta.isCover ? "Detach cover photo from this stack (next best photo becomes cover)" : "Detach this photo from the stack as a standalone photo"}">&#8599; Unstack</button>
              </div>`
            : "";
        return `
          <article class="lib-card ${stackExtraCls} ${isSelected ? "selected" : ""} ${isFocused ? "is-focused" : ""} ${item.is_offline ? "is-offline" : ""} ${isWinner ? "is-survey-winner" : ""} ${isLoser ? "is-survey-loser" : ""}"
                   tabindex="-1"
                   data-lib-idx="${idx}"
                   data-lib-path="${escHtml(path)}"
                   ${stackAttrs}
                   title="${escHtml(path)}">
            <div class="lib-card-media">
              <span class="grid-card-top-left">
                <input type="checkbox" class="file-checkbox lib-card-cb" ${isSelected ? "checked" : ""} aria-label="Select ${escHtml(name)}" />
              </span>
              ${pills.length ? `<span class="grid-card-top-right">${pills.join("")}</span>` : ""}
              <img class="lib-card-thumb" src="${escHtml(thumbUrl)}" loading="lazy" decoding="async" alt="${escHtml(name)}" />
              <button type="button" class="lib-card-enlarge-btn" data-lib-enlarge="${escHtml(path)}" title="View Large (Fullscreen Loupe)">&#x26F6;</button>
              <div class="lib-card-hover-bar" aria-label="Quick Rating, Label and Tags">
                <span class="lib-q-stars">${starBtnsHtml}</span>
                <span class="lib-q-dots">${colorDotsHtml}</span>
                <button type="button" class="lib-q-tag-btn" data-lib-quick-xmp="${escHtml(path)}" title="Edit XMP Metadata &amp; Tags">Tag</button>
              </div>
              <span class="lib-card-fallback hidden">NO PREVIEW</span>
            </div>
            <div class="lib-card-footer">
              <span class="lib-card-name" title="${escHtml(path)}">${escHtml(name)}</span>
              <span class="lib-card-meta">${escHtml(subParts.join(" · ") || getBasename(getParentDir(path)))}</span>
              ${stackMemberActionsHtml}
            </div>
          </article>
        `;
  }

  _renderCardsHtml(items, startIdx = 0) {
    return (Array.isArray(items) ? items : [])
      .map((item, relIdx) => this._renderSingleCardHtml(item, startIdx + relIdx, null))
      .join("");
  }

  applyXmpPatch(paths, patch = {}) {
    if (!paths || !patch || typeof patch !== "object") return false;
    const rawList = typeof paths === "string" ? [paths] : Array.from(paths);
    const pathSet = new Set(rawList.map((p) => String(p || "")).filter(Boolean));
    if (!pathSet.size) return false;

    let matchedItem = false;
    for (const item of this.items) {
      if (!item || !pathSet.has(String(item.path || ""))) continue;
      matchedItem = true;
      if ("rating" in patch) item.xmp_rating = patch.rating;
      if ("label" in patch) item.xmp_label = patch.label;
      if ("title" in patch) item.xmp_title = patch.title;
      if ("description" in patch) item.xmp_description = patch.description;
      if ("tags" in patch && Array.isArray(patch.tags)) {
        item.tags = patch.tags;
        item.xmp_tags = patch.tags;
      }
      if ("xmp_tags" in patch && Array.isArray(patch.xmp_tags)) {
        item.xmp_tags = patch.xmp_tags;
        item.tags = patch.xmp_tags;
      }
    }

    this.invalidateExifCache([...pathSet]);
    let patchedDom = false;
    if (matchedItem) {
      patchedDom = this.patchCardsInPlace(pathSet);
      if (!patchedDom && !this._hasPendingGridChunks()) {
        this.renderGrid();
      }
    } else {
      patchedDom = this.patchCardsInPlace(pathSet);
    }

    if (this.inspectorOpen && this.focusedPath && pathSet.has(this.focusedPath)) {
      this.renderInspector();
    }
    return patchedDom;
  }

  updateItemsXmpInPlace(paths, patch = {}) {
    return this.applyXmpPatch(paths, patch);
  }

  async quickUpdateXmp(path, patch = {}) {
    if (!path) return;
    if (!this._inFlightXmpPaths) this._inFlightXmpPaths = new Set();
    if (this._inFlightXmpPaths.has(path)) return;
    this._inFlightXmpPaths.add(path);
    try {
      await this.apiFetch("/api/xmp/metadata", {
        method: "POST",
        body: { paths: [path], ...patch },
      });
      for (const item of this.items) {
        if (item && item.path === path) {
          if ("rating" in patch) item.xmp_rating = patch.rating;
          if ("label" in patch) item.xmp_label = patch.label;
        }
      }
      this.onQuickXmpSynced?.(path, patch);
      this.applyXmpPatch([path], patch);
      this.loadFacets();
      if ("rating" in patch) {
        this.showToast(
          patch.rating > 0 ? `Saved ${patch.rating}★ to .xmp (Ctrl+Z Undo)` : "Cleared star rating (.xmp)",
          "success"
        );
      } else if ("label" in patch) {
        this.showToast(
          patch.label ? `Saved ${patch.label} label to .xmp (Ctrl+Z Undo)` : "Cleared color label (.xmp)",
          "success"
        );
      }
    } catch (err) {
      this.showToast(`Quick XMP update failed: ${err.message}`, "error");
    } finally {
      this._inFlightXmpPaths.delete(path);
    }
  }

  _getItemForCard(cardEl) {
    if (!cardEl) return null;
    const path = String(cardEl.getAttribute("data-lib-path") ?? cardEl.dataset?.libPath ?? "");
    const rawIdx = cardEl.getAttribute("data-lib-idx") ?? cardEl.dataset?.libIdx;
    if (rawIdx !== null && rawIdx !== undefined && rawIdx !== "") {
      const idx = Number(rawIdx);
      if (Number.isInteger(idx) && idx >= 0 && idx < this.items.length) {
        const candidate = this.items[idx];
        if (candidate && (!path || String(candidate.path || "") === path)) {
          return candidate;
        }
      }
    }
    if (path) {
      return this.items.find((it) => it && String(it.path || "") === path) || null;
    }
    return null;
  }

  _getStackMetaForCard(cardEl, item) {
    if (!cardEl) return null;
    const collapsedStackId = String(cardEl.getAttribute("data-stack-id") ?? cardEl.dataset?.stackId ?? "");
    if (collapsedStackId || cardEl.classList.contains("lib-stack-card")) {
      const entry = this._findStackEntry(collapsedStackId);
      if (!entry) return undefined;
      const ordered = this._getOrderedStackItems(entry);
      const selectedInStack = ordered.filter((it) => this.selectedPaths.has(String(it?.path || ""))).length;
      return {
        kind: "collapsed",
        stackId: collapsedStackId,
        count: ordered.length,
        avgSim: Number(entry.avg_sim || 0),
        selectedInStack,
      };
    }
    const memberStackId = String(cardEl.getAttribute("data-stack-member-of") ?? cardEl.dataset?.stackMemberOf ?? "");
    if (memberStackId || cardEl.classList.contains("lib-stack-member-card")) {
      const entry = this._findStackEntry(memberStackId);
      if (!entry) return undefined;
      const ordered = this._getOrderedStackItems(entry);
      const itemPath = String(item?.path ?? cardEl.getAttribute("data-lib-path") ?? "");
      const isCover = ordered.length > 0 && String(ordered[0]?.path || "") === itemPath;
      return {
        kind: "expanded_member",
        stackId: memberStackId,
        isCover,
      };
    }
    return null;
  }

  _patchExpandedStackHeaderDom(stackId) {
    if (!stackId || !this.el.grid) return false;
    const entry = this._findStackEntry(stackId);
    if (!entry) return false;
    const ordered = this._getOrderedStackItems(entry);
    const avgPct = Math.round(Number(entry.avg_sim || 0) * 100);
    const selectedInStack = ordered.filter((it) => this.selectedPaths.has(String(it?.path || ""))).length;
    const allSelected = selectedInStack === ordered.length && ordered.length > 0;
    let updated = false;
    this.el.grid.querySelectorAll(".lib-stack-group").forEach((groupEl) => {
      const gid = String(groupEl.getAttribute("data-stack-group") ?? groupEl.dataset?.stackGroup ?? "");
      if (gid !== String(stackId)) return;
      const metaEl = groupEl.querySelector(".lib-stack-group-meta");
      if (metaEl) {
        metaEl.textContent = `${ordered.length} similar photos \u00b7 avg ${avgPct}%${selectedInStack > 0 ? ` \u00b7 ${selectedInStack} selected` : ""}`;
      }
      const selAllBtn = groupEl.querySelector("[data-stack-select-all]");
      if (selAllBtn) {
        selAllBtn.textContent = allSelected ? "Deselect Set" : "Select Set";
      }
      updated = true;
    });
    return updated;
  }

  patchCardInPlace(path) {
    if (!path) return false;
    return this.patchCardsInPlace([path]);
  }

  patchCardsInPlace(paths) {
    if (!paths || !this.el.grid) return false;
    if (!this.el.grid.querySelector(".library-grid, .lib-stack-grid")) return false;
    const rawList = typeof paths === "string" ? [paths] : Array.from(paths);
    const targetSet = new Set(rawList.map((p) => String(p || "")).filter(Boolean));
    if (!targetSet.size) return false;

    const affectedStackIds = new Set();
    if (this.stackMode && Array.isArray(this.stackData?.entries)) {
      for (const entry of this.stackData.entries) {
        if (entry?.kind !== "stack" || !Array.isArray(entry.items)) continue;
        for (const it of entry.items) {
          if (targetSet.has(String(it?.path || ""))) {
            affectedStackIds.add(String(entry.stack_id || ""));
            break;
          }
        }
      }
    }

    const matchedCards = [];
    this.el.grid.querySelectorAll(".lib-card").forEach((cardEl) => {
      const cardPath = String(cardEl.getAttribute("data-lib-path") ?? cardEl.dataset?.libPath ?? "");
      const collapsedId = String(cardEl.getAttribute("data-stack-id") ?? cardEl.dataset?.stackId ?? "");
      if ((cardPath && targetSet.has(cardPath)) || (collapsedId && affectedStackIds.has(collapsedId))) {
        matchedCards.push(cardEl);
      }
    });

    const tpl = this._patchTemplate || (this._patchTemplate = document.createElement("template"));
    let patchedCount = 0;

    for (const cardEl of matchedCards) {
      const item = this._getItemForCard(cardEl);
      if (!item) continue;
      const stackMeta = this._getStackMetaForCard(cardEl, item);
      if (stackMeta === undefined) {
        return false;
      }
      const rawIdx = Number(cardEl.getAttribute("data-lib-idx") ?? cardEl.dataset?.libIdx);
      const idx = Number.isInteger(rawIdx) && rawIdx >= 0 ? rawIdx : 0;
      tpl.innerHTML = this._renderSingleCardHtml(item, idx, stackMeta).trim();
      const newCard = tpl.content.firstElementChild;
      if (!newCard) continue;

      cardEl.className = newCard.className;

      const cb = cardEl.querySelector(".lib-card-cb");
      const newCb = newCard.querySelector(".lib-card-cb");
      if (cb && newCb) {
        cb.checked = newCb.checked;
      }

      const mediaEl = cardEl.querySelector(".lib-card-media");
      const oldPills = mediaEl?.querySelector(".grid-card-top-right") || null;
      const newPills = newCard.querySelector(".grid-card-top-right") || null;
      if (oldPills && newPills) {
        if (oldPills.innerHTML !== newPills.innerHTML) {
          oldPills.innerHTML = newPills.innerHTML;
        }
      } else if (!oldPills && newPills && mediaEl) {
        const topLeft = mediaEl.querySelector(".grid-card-top-left");
        if (topLeft) {
          topLeft.insertAdjacentElement("afterend", newPills);
        } else {
          mediaEl.prepend(newPills);
        }
      } else if (oldPills && !newPills) {
        oldPills.remove();
      }

      const imgEl = cardEl.querySelector(".lib-card-thumb");
      const newImgEl = newCard.querySelector(".lib-card-thumb");
      if (imgEl && newImgEl) {
        const prevSrc = imgEl.getAttribute("src") || "";
        const nextSrc = newImgEl.getAttribute("src") || "";
        if (prevSrc !== nextSrc) {
          imgEl.style.display = "";
          const fallbackEl = cardEl.querySelector(".lib-card-fallback");
          if (fallbackEl) fallbackEl.classList.add("hidden");
          imgEl.setAttribute("src", nextSrc);
        }
      }

      const hoverBar = cardEl.querySelector(".lib-card-hover-bar");
      const newHoverBar = newCard.querySelector(".lib-card-hover-bar");
      if (hoverBar && newHoverBar && hoverBar.innerHTML !== newHoverBar.innerHTML) {
        hoverBar.innerHTML = newHoverBar.innerHTML;
      }

      const footer = cardEl.querySelector(".lib-card-footer");
      const newFooter = newCard.querySelector(".lib-card-footer");
      if (footer && newFooter && footer.innerHTML !== newFooter.innerHTML) {
        footer.innerHTML = newFooter.innerHTML;
      }

      patchedCount += 1;
    }

    let stackHeaderUpdated = false;
    for (const sid of affectedStackIds) {
      if (this._patchExpandedStackHeaderDom(sid)) {
        stackHeaderUpdated = true;
      }
    }

    return patchedCount > 0 || stackHeaderUpdated;
  }

  _ensureGridDelegatedEvents() {
    if (!this.el.grid) return;
    if (this._gridDelegatedBound && this._delegatedGridEl === this.el.grid) return;
    this._gridDelegatedBound = true;
    this._delegatedGridEl = this.el.grid;
    const gridEl = this.el.grid;

    gridEl.addEventListener(
      "error",
      (e) => {
        const target = e.target;
        if (!target || !target.classList || !target.classList.contains("lib-card-thumb")) return;
        target.style.display = "none";
        const cardEl = target.closest(".lib-card");
        const fallbackEl = cardEl?.querySelector(".lib-card-fallback");
        if (fallbackEl) fallbackEl.classList.remove("hidden");
      },
      true
    );

    gridEl.addEventListener("click", (e) => {
      const target = e.target;
      if (!target || typeof target.closest !== "function") return;
      const cardEl = target.closest(".lib-card");
      if (!cardEl || !gridEl.contains(cardEl)) {
        const stackToggleHeadBtn = target.closest(".lib-stack-group-head [data-stack-toggle]");
        if (stackToggleHeadBtn && gridEl.contains(stackToggleHeadBtn)) {
          e.stopPropagation();
          this.toggleStackExpanded(String(stackToggleHeadBtn.dataset.stackToggle || ""));
          return;
        }
        const pickBestBtn = target.closest("[data-stack-pick-best]");
        if (pickBestBtn && gridEl.contains(pickBestBtn)) {
          e.stopPropagation();
          this.pickBestInStack(String(pickBestBtn.dataset.stackPickBest || ""));
          return;
        }
        const stackSurveyBtn = target.closest("[data-stack-survey]");
        if (stackSurveyBtn && gridEl.contains(stackSurveyBtn)) {
          e.stopPropagation();
          this.openStackInSurvey(String(stackSurveyBtn.dataset.stackSurvey || ""));
          return;
        }
        const stackCompareBtn = target.closest("[data-stack-compare]");
        if (stackCompareBtn && gridEl.contains(stackCompareBtn)) {
          e.stopPropagation();
          this.compareStackTop2(String(stackCompareBtn.dataset.stackCompare || ""));
          return;
        }
        const stackSelectAllBtn = target.closest("[data-stack-select-all]");
        if (stackSelectAllBtn && gridEl.contains(stackSelectAllBtn)) {
          e.stopPropagation();
          this.toggleSelectStack(String(stackSelectAllBtn.dataset.stackSelectAll || ""));
        }
        return;
      }

      const path = String(cardEl.getAttribute("data-lib-path") ?? cardEl.dataset?.libPath ?? "");
      if (!path) return;

      const stackToggleBtn = target.closest("[data-stack-toggle]");
      if (stackToggleBtn && cardEl.contains(stackToggleBtn)) {
        e.stopPropagation();
        this.toggleStackExpanded(String(stackToggleBtn.dataset.stackToggle || ""));
        return;
      }
      const pinCoverBtn = target.closest("[data-stack-pin-cover]");
      if (pinCoverBtn && cardEl.contains(pinCoverBtn)) {
        e.stopPropagation();
        this.pinStackCover(
          String(pinCoverBtn.dataset.stackPinCover || ""),
          String(pinCoverBtn.dataset.stackCoverPath || path)
        );
        return;
      }
      const unstackBtn = target.closest("[data-stack-unstack]");
      if (unstackBtn && cardEl.contains(unstackBtn)) {
        e.stopPropagation();
        this.unstackPhotoFromStack(
          String(unstackBtn.dataset.stackUnstack || ""),
          String(unstackBtn.dataset.stackUnstackPath || path)
        );
        return;
      }
      const quickStarBtn = target.closest("[data-lib-quick-star]");
      if (quickStarBtn && cardEl.contains(quickStarBtn)) {
        e.stopPropagation();
        const starVal = Number(quickStarBtn.dataset.libQuickStar || 0);
        const curItem = this._getItemForCard(cardEl);
        const nextRating = Number(curItem?.xmp_rating || 0) === starVal ? 0 : starVal;
        this.quickUpdateXmp(path, { rating: nextRating });
        return;
      }
      const quickLabelBtn = target.closest("[data-lib-quick-label]");
      if (quickLabelBtn && cardEl.contains(quickLabelBtn)) {
        e.stopPropagation();
        const lblVal = String(quickLabelBtn.dataset.libQuickLabel || "");
        const curItem = this._getItemForCard(cardEl);
        const curLbl = String(curItem?.xmp_label || "").trim().toLowerCase();
        const nextLabel = curLbl === lblVal.toLowerCase() ? "" : lblVal;
        this.quickUpdateXmp(path, { label: nextLabel });
        return;
      }
      const quickXmpBtn = target.closest("[data-lib-quick-xmp]");
      if (quickXmpBtn && cardEl.contains(quickXmpBtn)) {
        e.stopPropagation();
        this.setFocusedPath(path);
        this.onEditXmp?.(path);
        return;
      }
      const enlargeBtn = target.closest("[data-lib-enlarge]");
      if (enlargeBtn && cardEl.contains(enlargeBtn)) {
        e.stopPropagation();
        const targetPath = enlargeBtn.dataset.libEnlarge || path;
        this.setFocusedPath(targetPath);
        const item = this._getItemForCard(cardEl);
        if (item && String(item.media_type || "").toLowerCase() === "video") {
          this.onOpenVideo?.(item);
        } else {
          this.onOpenSinglePreview?.(targetPath);
        }
        return;
      }
      const unmarkBtn = target.closest("[data-lib-unmark-winner]");
      if (unmarkBtn && cardEl.contains(unmarkBtn)) {
        e.stopPropagation();
        this.onToggleWinner?.(unmarkBtn.dataset.libUnmarkWinner || path);
        return;
      }
      const unmarkLoserBtn = target.closest("[data-lib-unmark-loser]");
      if (unmarkLoserBtn && cardEl.contains(unmarkLoserBtn)) {
        e.stopPropagation();
        this.onToggleLoser?.(unmarkLoserBtn.dataset.libUnmarkLoser || path);
        return;
      }

      const cb = cardEl.querySelector(".lib-card-cb");
      if (e.shiftKey && this._lastSelectedPath) {
        const orderedPaths = this._getVisibleOrderedPaths();
        const anchorIdx = orderedPaths.indexOf(this._lastSelectedPath);
        const targetIdx = orderedPaths.indexOf(path);
        if (anchorIdx >= 0 && targetIdx >= 0) {
          const lo = Math.min(anchorIdx, targetIdx);
          const hi = Math.max(anchorIdx, targetIdx);
          const rangePaths = orderedPaths.slice(lo, hi + 1);
          for (const rp of rangePaths) {
            this.selectedPaths.add(rp);
          }
          if (!this.patchCardsInPlace(rangePaths) && !this._hasPendingGridChunks()) {
            this.renderGrid();
          }
          this._lastSelectedPath = path;
          this.setFocusedPath(path);
          this.renderStatusBar();
          this._updateToolbarButtons();
          return;
        }
      }
      if (target === cb) {
        if (cb.checked) this.selectedPaths.add(path);
        else this.selectedPaths.delete(path);
      } else {
        if (this.selectedPaths.has(path)) this.selectedPaths.delete(path);
        else this.selectedPaths.add(path);
        if (cb) cb.checked = this.selectedPaths.has(path);
      }
      this._lastSelectedPath = path;
      cardEl.classList.toggle("selected", this.selectedPaths.has(path));
      if (this.stackMode && (cardEl.classList.contains("lib-stack-card") || cardEl.classList.contains("lib-stack-member-card"))) {
        this.patchCardInPlace(path);
      }
      this.setFocusedPath(path);
      this.renderStatusBar();
      this._updateToolbarButtons();
    });

    gridEl.addEventListener("dblclick", (e) => {
      const target = e.target;
      if (!target || typeof target.closest !== "function") return;
      const cardEl = target.closest(".lib-card");
      if (!cardEl || !gridEl.contains(cardEl)) return;
      if (
        target.closest(
          "[data-stack-toggle], [data-stack-pin-cover], [data-stack-unstack], [data-lib-quick-star], [data-lib-quick-label], [data-lib-quick-xmp], [data-lib-enlarge], [data-lib-unmark-winner], [data-lib-unmark-loser]"
        )
      ) {
        return;
      }
      const path = String(cardEl.getAttribute("data-lib-path") ?? cardEl.dataset?.libPath ?? "");
      if (!path) return;
      const item = this._getItemForCard(cardEl);
      if (item && String(item.media_type || "").toLowerCase() === "video") {
        this.onOpenVideo?.(item);
        return;
      }
      let paths = [];
      if (this.selectedPaths.size >= 2 && this.selectedPaths.has(path)) {
        paths = [...this.selectedPaths].slice(0, 180);
      } else {
        const allImgs = this.items
          .filter((it) => it?.path && String(it.media_type || "image").toLowerCase() !== "video")
          .map((it) => it.path);
        const curIdx = allImgs.indexOf(path);
        const start = curIdx >= 0 ? Math.max(0, curIdx) : 0;
        paths = allImgs.slice(start, start + 180);
        if (!paths.includes(path)) paths = [path, ...paths].slice(0, 180);
      }
      this.onOpenSurvey?.(paths, `Library Survey (${paths.length} photos)`);
    });

    gridEl.addEventListener("contextmenu", (e) => {
      const target = e.target;
      if (!target || typeof target.closest !== "function") return;
      const cardEl = target.closest(".lib-card");
      if (!cardEl || !gridEl.contains(cardEl)) return;
      const path = String(cardEl.getAttribute("data-lib-path") ?? cardEl.dataset?.libPath ?? "");
      if (!path) return;
      e.preventDefault();
      const rawIdx = Number(cardEl.getAttribute("data-lib-idx") ?? cardEl.dataset?.libIdx);
      const item = this._getItemForCard(cardEl) || { path };
      const root = this.roots.find((r) => String(r.id) === String(item.root_id));
      const enriched = {
        ...item,
        path,
        is_protected: Boolean(root?.is_protected),
        is_selected: this.selectedPaths.has(path),
      };
      const resolvedIdx = Number.isInteger(rawIdx) && rawIdx >= 0 ? rawIdx : this.items.indexOf(item);
      this.onContextMenu?.(e.clientX, e.clientY, enriched, resolvedIdx >= 0 ? resolvedIdx : 0);
    });
  }

  _bindCardEvents(_cardNodes = null) {
    this._ensureGridDelegatedEvents();
  }

  _hideSidebarContextMenu() {
    if (this._sidebarCtxEl) {
      this._sidebarCtxEl.classList.add("hidden");
    }
    if (this._onDocClickSidebarCtx) {
      document.removeEventListener("click", this._onDocClickSidebarCtx);
    }
    if (this._onKeySidebarCtx) {
      document.removeEventListener("keydown", this._onKeySidebarCtx);
    }
  }

  _showSidebarContextMenu(x, y, actions) {
    if (!this._sidebarCtxEl) {
      const el = document.createElement("div");
      el.className = "context-menu hidden";
      el.setAttribute("role", "menu");
      document.body.appendChild(el);
      this._sidebarCtxEl = el;
    }
    if (!this._onDocClickSidebarCtx) {
      this._onDocClickSidebarCtx = (ev) => {
        if (this._sidebarCtxEl && !this._sidebarCtxEl.contains(ev.target)) {
          this._hideSidebarContextMenu();
        }
      };
    }
    if (!this._onKeySidebarCtx) {
      this._onKeySidebarCtx = (ev) => {
        if (ev.key === "Escape") this._hideSidebarContextMenu();
      };
    }

    const menu = this._sidebarCtxEl;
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
      btn.disabled = Boolean(act.disabled);
      btn.textContent = act.label;
      btn.addEventListener("click", (ev) => {
        ev.stopPropagation();
        if (btn.disabled) return;
        this._hideSidebarContextMenu();
        act.run?.();
      });
      menu.appendChild(btn);
    }

    menu.classList.remove("hidden");
    const rect = menu.getBoundingClientRect();
    const left = Math.min(x, window.innerWidth - rect.width - 8);
    const top = Math.min(y, window.innerHeight - rect.height - 8);
    menu.style.left = `${Math.max(8, left)}px`;
    menu.style.top = `${Math.max(8, top)}px`;
    setTimeout(() => {
      document.addEventListener("click", this._onDocClickSidebarCtx);
      document.addEventListener("keydown", this._onKeySidebarCtx);
    }, 0);
  }

  _cancelPendingGridChunks() {
    this._renderSeq += 1;
    if (this._renderRafId !== null) {
      if (typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(this._renderRafId);
      } else {
        clearTimeout(this._renderRafId);
      }
      this._renderRafId = null;
    }
    this._pendingChunkCursor = 0;
    this._pendingChunkTargetLen = 0;
  }

  _hasPendingGridChunks() {
    return this._renderRafId !== null && this._pendingChunkCursor < this._pendingChunkTargetLen;
  }

  _scheduleRemainingGridChunks(startIdx, targetLen, seq) {
    const CHUNK_SIZE = 240;
    this._pendingChunkCursor = startIdx;
    this._pendingChunkTargetLen = targetLen;
    const scheduleFrame =
      typeof requestAnimationFrame === "function" ? requestAnimationFrame : (cb) => setTimeout(cb, 0);

    const pumpChunk = () => {
      if (seq !== this._renderSeq) return;
      this._renderRafId = null;
      const gridContainer = this.el.grid?.querySelector(".library-grid");
      if (!gridContainer) {
        this._pendingChunkCursor = 0;
        this._pendingChunkTargetLen = 0;
        return;
      }
      const start = this._pendingChunkCursor;
      const target = Math.min(this._pendingChunkTargetLen, this.items.length);
      if (start >= target) {
        this._pendingChunkCursor = 0;
        this._pendingChunkTargetLen = 0;
        return;
      }
      const end = Math.min(start + CHUNK_SIZE, target);
      const slice = this.items.slice(start, end);
      if (slice.length > 0) {
        gridContainer.insertAdjacentHTML("beforeend", this._renderCardsHtml(slice, start));
      }
      this._pendingChunkCursor = end;
      if (end < target) {
        this._renderRafId = scheduleFrame(pumpChunk);
      } else {
        this._pendingChunkCursor = 0;
        this._pendingChunkTargetLen = 0;
      }
    };

    this._renderRafId = scheduleFrame(pumpChunk);
  }

  _shouldVirtualizeGrid() {
    const stackOff = !this.stackMode || this.stackMode === "off";
    return Boolean(
      this.showAllMode &&
        stackOff &&
        Array.isArray(this.items) &&
        this.items.length > VIRTUAL_GRID_THRESHOLD
    );
  }

  _resolveVirtualScrollContainer() {
    const el = this.el.grid;
    if (!el) return null;
    if (el.classList?.contains("library-grid-scroll")) return el;
    let cur = el;
    while (cur && cur !== document.body && cur !== document.documentElement) {
      const oy = typeof getComputedStyle === "function" ? getComputedStyle(cur).overflowY : "";
      if (oy === "auto" || oy === "scroll" || oy === "overlay") return cur;
      cur = cur.parentElement;
    }
    return el;
  }

  _measureVirtualGridMetrics(gridInner, scrollEl) {
    const vg = this._virtualGrid;
    let cols = vg.cols || 4;
    let rowGap = 10;
    let colGap = 10;
    if (gridInner && typeof getComputedStyle === "function") {
      const cs = getComputedStyle(gridInner);
      rowGap = parseFloat(cs.rowGap || cs.gap) || 10;
      colGap = parseFloat(cs.columnGap || cs.gap) || 10;
      const gtc = String(cs.gridTemplateColumns || "").trim();
      const tracks = gtc
        ? gtc.split(/\s+/).filter((tok) => /^\d+(\.\d+)?px$/i.test(tok))
        : [];
      if (tracks.length > 0) {
        cols = tracks.length;
      } else {
        const availW = gridInner.clientWidth || Math.max(0, (scrollEl?.clientWidth || 0) - 28);
        if (availW > 0) {
          cols = Math.max(1, Math.floor((availW + colGap) / (192 + colGap)));
        }
      }
    }
    cols = Math.max(1, cols);
    let rowHeight = vg.rowHeight > 40 ? vg.rowHeight : 256;
    const firstCard = gridInner?.querySelector(".lib-card");
    if (firstCard && firstCard.offsetHeight > 40) {
      rowHeight = Math.round(firstCard.offsetHeight + rowGap);
    }
    vg.cols = cols;
    vg.rowHeight = rowHeight;
    return { cols, rowHeight, rowGap };
  }

  _activateVirtualGrid() {
    const vg = this._virtualGrid;
    const scrollEl = this._resolveVirtualScrollContainer();
    if (!scrollEl) return;
    if (vg.scrollEl && vg.scrollEl !== scrollEl) {
      this._teardownVirtualGrid();
    }
    vg.scrollEl = scrollEl;
    if (!vg.boundScroll) {
      vg.boundScroll = () => {
        if (!vg.active) return;
        if (vg.rafId) return;
        const schedule =
          typeof requestAnimationFrame === "function" ? requestAnimationFrame : (cb) => setTimeout(cb, 16);
        vg.rafId = schedule(() => {
          vg.rafId = 0;
          if (!vg.active) return;
          this._renderVirtualWindow(false);
        });
      };
      scrollEl.addEventListener("scroll", vg.boundScroll, { passive: true });
    }
    if (!vg.resizeObserver && typeof ResizeObserver !== "undefined") {
      vg.resizeObserver = new ResizeObserver(() => {
        if (!vg.active) return;
        if (vg.rafId) return;
        const schedule =
          typeof requestAnimationFrame === "function" ? requestAnimationFrame : (cb) => setTimeout(cb, 16);
        vg.rafId = schedule(() => {
          vg.rafId = 0;
          if (!vg.active) return;
          this._renderVirtualWindow(true);
        });
      });
      vg.resizeObserver.observe(scrollEl);
    }
    vg.active = true;
  }

  _teardownVirtualGrid() {
    const vg = this._virtualGrid;
    if (!vg) return;
    if (vg.rafId) {
      if (typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(vg.rafId);
      } else {
        clearTimeout(vg.rafId);
      }
      vg.rafId = 0;
    }
    if (vg.scrollEl && vg.boundScroll) {
      vg.scrollEl.removeEventListener("scroll", vg.boundScroll);
    }
    if (vg.resizeObserver) {
      try {
        vg.resizeObserver.disconnect();
      } catch {
        // ignore observer cleanup errors
      }
    }
    const gridInner = this.el.grid?.querySelector(".library-grid");
    if (gridInner) {
      gridInner.classList.remove("is-virtualized");
      gridInner.style.paddingTop = "";
      gridInner.style.paddingBottom = "";
    }
    vg.active = false;
    vg.startIdx = 0;
    vg.endIdx = 0;
    vg.scrollEl = null;
    vg.boundScroll = null;
    vg.resizeObserver = null;
  }

  _renderVirtualWindow(force = false, _allowRemeasure = true) {
    if (!this.el.grid) return;
    const vg = this._virtualGrid;
    const scrollEl = vg.scrollEl || this._resolveVirtualScrollContainer();
    if (!scrollEl) return;

    let gridInner = this.el.grid.querySelector(".library-grid");
    if (!gridInner) {
      this.el.grid.innerHTML = `<div class="library-grid is-virtualized"></div>`;
      gridInner = this.el.grid.querySelector(".library-grid");
    }
    if (!gridInner) return;
    gridInner.classList.add("is-virtualized");

    const prevStart = vg.startIdx;
    const prevEnd = vg.endIdx;
    const prevCols = vg.cols;
    const { cols, rowHeight, rowGap } = this._measureVirtualGridMetrics(gridInner, scrollEl);

    const totalItems = this.items.length;
    const totalRows = Math.max(1, Math.ceil(totalItems / cols));
    const gridOffsetTop = gridInner.offsetParent === scrollEl ? gridInner.offsetTop : 0;
    const relScrollTop = Math.max(0, (scrollEl.scrollTop || 0) - gridOffsetTop);
    const viewportHeight = Math.max(scrollEl.clientHeight || 0, 600);

    const firstRow = Math.max(0, Math.floor(relScrollTop / rowHeight) - VIRTUAL_OVERSCAN_ROWS);
    const lastRow = Math.min(
      totalRows - 1,
      Math.ceil((relScrollTop + viewportHeight) / rowHeight) + VIRTUAL_OVERSCAN_ROWS
    );
    const startIdx = firstRow * cols;
    const endIdx = Math.min(totalItems, (lastRow + 1) * cols);

    if (!force && vg.active && startIdx === prevStart && endIdx === prevEnd && cols === prevCols) {
      return;
    }

    const topPad = firstRow * rowHeight;
    const bottomPad = Math.max(0, (totalRows - lastRow - 1) * rowHeight);
    gridInner.style.paddingTop = `${topPad}px`;
    gridInner.style.paddingBottom = `${bottomPad}px`;
    const slice = this.items.slice(startIdx, endIdx);
    gridInner.innerHTML = this._renderCardsHtml(slice, startIdx);

    vg.active = true;
    vg.startIdx = startIdx;
    vg.endIdx = endIdx;

    if (_allowRemeasure) {
      const firstCard = gridInner.querySelector(".lib-card");
      if (firstCard && firstCard.offsetHeight > 40) {
        const measured = Math.round(firstCard.offsetHeight + rowGap);
        if (Math.abs(measured - rowHeight) >= 4) {
          vg.rowHeight = measured;
          this._renderVirtualWindow(true, false);
        }
      }
    }
  }

  renderGrid() {
    this._cancelPendingGridChunks();
    if (!this.el.grid) return;
    this._ensureGridDelegatedEvents();
    if (this.stackMode && this.stackData) {
      this._teardownVirtualGrid();
      this._renderStackedGrid();
      return;
    }
    if (!this.items.length) {
      this._teardownVirtualGrid();
      const emptyMsg = !this.roots.length
        ? `<h3>Persistent Photo Library</h3><p>Add your archive folders to index &amp; browse 100,000+ photos instantly with Visual Timeline, People, Places, and Hybrid CLIP search.</p>`
        : `<h3>No Matching Library Photos</h3><p>Try clearing a facet filter or adjusting your search query.</p>`;
      this.el.grid.innerHTML = `<div class="empty-state">${emptyMsg}</div>`;
      return;
    }
    if (this._shouldVirtualizeGrid()) {
      this._activateVirtualGrid();
      this._renderVirtualWindow(true);
      return;
    }
    this._teardownVirtualGrid();
    const INITIAL_SYNC_CARDS = 180;
    const CHUNK_THRESHOLD = 240;
    if (this.items.length <= CHUNK_THRESHOLD) {
      this.el.grid.innerHTML = `<div class="library-grid">${this._renderCardsHtml(this.items, 0)}</div>`;
      return;
    }
    const seq = this._renderSeq;
    const firstSlice = this.items.slice(0, INITIAL_SYNC_CARDS);
    this.el.grid.innerHTML = `<div class="library-grid">${this._renderCardsHtml(firstSlice, 0)}</div>`;
    this._scheduleRemainingGridChunks(firstSlice.length, this.items.length, seq);
  }

  _getOrderedStackItems(entry) {
    const rawItems = Array.isArray(entry?.items) ? entry.items : [];
    const overridePath = this._stackCoverOverride.get(String(entry?.stack_id || ""));
    if (!overridePath) return rawItems;
    const idx = rawItems.findIndex((it) => String(it?.path || "") === overridePath);
    if (idx <= 0) return rawItems;
    return [rawItems[idx], ...rawItems.slice(0, idx), ...rawItems.slice(idx + 1)];
  }

  _renderStackedGrid() {
    if (!this.el.grid) return;
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    if (!entries.length) {
      const msg = this.stackConfig.only_stacks
        ? `<h3>No Similar Photo Stacks Found</h3><p>Try switching similarity to <strong>Loose</strong>, unchecking <strong>Stacks Only</strong>, or syncing AI vectors first.</p>`
        : `<h3>No Matching Library Photos</h3><p>Try clearing a facet filter or adjusting your search query.</p>`;
      this.el.grid.innerHTML = `<div class="empty-state">${msg}</div>`;
      return;
    }

    const idxByPath = new Map();
    this.items.forEach((it, i) => {
      const p = String(it?.path || "");
      if (p && !idxByPath.has(p)) idxByPath.set(p, i);
    });

    let stackOrdinal = 0;
    const chunks = [];
    for (const entry of entries) {
      if (entry.kind === "stack") {
        stackOrdinal += 1;
        const stackId = String(entry.stack_id || `stk_${stackOrdinal}`);
        const ordered = this._getOrderedStackItems(entry);
        if (!ordered.length) continue;
        const avgPct = Math.round(Number(entry.avg_sim || 0) * 100);
        const isExpanded = this.expandedStackIds.has(stackId);
        const selectedInStack = ordered.filter((it) => this.selectedPaths.has(String(it.path || ""))).length;
        const allSelected = selectedInStack === ordered.length && ordered.length > 0;

        if (!isExpanded) {
          const cover = ordered[0];
          const flatIdx = idxByPath.get(String(cover.path || "")) ?? 0;
          chunks.push(
            this._renderSingleCardHtml(cover, flatIdx, {
              kind: "collapsed",
              stackId,
              count: ordered.length,
              avgSim: Number(entry.avg_sim || 0),
              selectedInStack,
            })
          );
        } else {
          const memberHtml = ordered
            .map((it, mIdx) => {
              const flatIdx = idxByPath.get(String(it.path || "")) ?? 0;
              return this._renderSingleCardHtml(it, flatIdx, {
                kind: "expanded_member",
                stackId,
                isCover: mIdx === 0,
              });
            })
            .join("");
          chunks.push(`
            <section class="lib-stack-group" data-stack-group="${escHtml(stackId)}">
              <header class="lib-stack-group-head">
                <div class="lib-stack-group-info">
                  <span class="lib-stack-group-badge">&#128218; Stack #${stackOrdinal}</span>
                  <span class="lib-stack-group-meta">${ordered.length} similar photos &middot; avg ${avgPct}%${selectedInStack > 0 ? ` &middot; ${selectedInStack} selected` : ""}</span>
                </div>
                <div class="lib-stack-group-actions">
                  <button type="button" class="btn btn-accent-soft btn-xs" data-stack-pick-best="${escHtml(stackId)}" title="Mark the cover photo as ★ Winner and all other photos in this stack as Rejected">&#9733; Pick Best (Reject Rest)</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-survey="${escHtml(stackId)}" title="Open all photos in this stack in Knockout Survey">Survey</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-compare="${escHtml(stackId)}" title="Compare this stack side-by-side in A/B Compare with knockout &amp; auto-next">A/B Compare</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-select-all="${escHtml(stackId)}" title="Select all photos in this stack for batch actions (Stars, Labels, Tags, Album, Trash)">${allSelected ? "Deselect Set" : "Select Set"}</button>
                  <button type="button" class="btn btn-ghost btn-xs" data-stack-toggle="${escHtml(stackId)}" title="Collapse stack back into a single card">&#9650; Collapse</button>
                </div>
              </header>
              <div class="library-grid lib-stack-group-grid">${memberHtml}</div>
            </section>
          `);
        }
      } else if (entry.item) {
        const flatIdx = idxByPath.get(String(entry.item.path || "")) ?? 0;
        chunks.push(this._renderSingleCardHtml(entry.item, flatIdx, null));
      }
    }

    this._ensureGridDelegatedEvents();
    const CHUNK_THRESHOLD = 240;
    const INITIAL_SYNC_CHUNKS = 180;
    if (chunks.length <= CHUNK_THRESHOLD) {
      this.el.grid.innerHTML = `<div class="library-grid">${chunks.join("")}</div>`;
      return;
    }
    const seq = this._renderSeq;
    this.el.grid.innerHTML = `<div class="library-grid">${chunks.slice(0, INITIAL_SYNC_CHUNKS).join("")}</div>`;
    let cursor = INITIAL_SYNC_CHUNKS;
    const scheduleFrame =
      typeof requestAnimationFrame === "function" ? requestAnimationFrame : (cb) => setTimeout(cb, 0);
    const pumpStackChunks = () => {
      if (seq !== this._renderSeq) return;
      this._renderRafId = null;
      const gridContainer = this.el.grid?.querySelector(".library-grid");
      if (!gridContainer || cursor >= chunks.length) return;
      const end = Math.min(cursor + CHUNK_THRESHOLD, chunks.length);
      gridContainer.insertAdjacentHTML("beforeend", chunks.slice(cursor, end).join(""));
      cursor = end;
      if (cursor < chunks.length) {
        this._renderRafId = scheduleFrame(pumpStackChunks);
      }
    };
    this._renderRafId = scheduleFrame(pumpStackChunks);
  }

  _bindStackGroupEvents() {
    this._ensureGridDelegatedEvents();
  }

  _findStackEntry(stackId) {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    return entries.find((e) => e.kind === "stack" && String(e.stack_id) === String(stackId)) || null;
  }

  _syncStackBarUi() {
    if (this.el.btnStackSimilar) {
      this.el.btnStackSimilar.classList.toggle("active", this.stackMode);
      this.el.btnStackSimilar.setAttribute("aria-pressed", this.stackMode ? "true" : "false");
      this.el.btnStackSimilar.textContent = this.stackMode ? "Stack Similar: On" : "Stack Similar";
    }
    if (this.el.stackBar) {
      this.el.stackBar.classList.toggle("hidden", !this.stackMode);
    }
    const isBurst = this.stackConfig.mode === "burst";
    if (this.el.btnStackModeVisual) {
      this.el.btnStackModeVisual.classList.toggle("active", !isBurst);
      this.el.btnStackModeVisual.setAttribute("aria-pressed", !isBurst ? "true" : "false");
    }
    if (this.el.btnStackModeBurst) {
      this.el.btnStackModeBurst.classList.toggle("active", isBurst);
      this.el.btnStackModeBurst.setAttribute("aria-pressed", isBurst ? "true" : "false");
    }
    if (this.el.stackWindowWrap) {
      this.el.stackWindowWrap.classList.toggle("hidden", !isBurst);
    }
    if (this.el.stackSensitivity) {
      this.el.stackSensitivity.value = this.stackConfig.stack_sensitivity || "balanced";
    }
    if (this.el.stackWindow) {
      this.el.stackWindow.value = String(this.stackConfig.time_window_sec || 300);
    }
    if (this.el.chkStackOnly) {
      this.el.chkStackOnly.checked = Boolean(this.stackConfig.only_stacks);
    }
    if (this.el.stackSummary) {
      if (this.stackMode && this.stackData) {
        const sc = Number(this.stackData.stack_count || 0);
        const si = Number(this.stackData.stacked_items || 0);
        const tot = Number(this.stackData.total_items || 0);
        const usedEmb = Number(this.stackData.used_embeddings || 0);
        const ms = Math.round(Number(this.stackData.took_ms || 0));
        if (sc === 0 && tot > 0 && usedEmb === 0) {
          this.el.stackSummary.textContent = "0 stacks · No AI vectors indexed yet — click Sync Library";
        } else {
          this.el.stackSummary.textContent = `${sc} stack${sc === 1 ? "" : "s"} · ${si} similar photos · ${ms} ms`;
        }
      } else {
        this.el.stackSummary.textContent = "";
      }
    }
    const hasCullableStacks = Boolean(
      this.stackMode &&
        Array.isArray(this.stackData?.entries) &&
        this.stackData.entries.some((e) => e.kind === "stack" && Array.isArray(e.items) && e.items.length >= 2)
    );
    if (this.el.btnAutoCullStacks) {
      this.el.btnAutoCullStacks.classList.toggle("hidden", !hasCullableStacks);
    }
    if (this.el.btnUndoAutoCull) {
      this.el.btnUndoAutoCull.classList.toggle("hidden", !this._lastStackCullSnapshot);
    }
    if (this.el.btnResetUnstacked) {
      const showResetUnstacked =
        Boolean(this.stackMode) && this.stackMode !== "off" && this._excludedStackCount > 0;
      this.el.btnResetUnstacked.classList.toggle("hidden", !showResetUnstacked);
      if (showResetUnstacked) {
        this.el.btnResetUnstacked.textContent = `Reset Unstacked (${this._excludedStackCount})`;
      }
    }
  }

  async toggleStackMode(force = null) {
    const next = force === null ? !this.stackMode : Boolean(force);
    this.stackMode = next;
    this._persistSetting({ library_stack_similar: next });
    if (!next) {
      this.stackData = null;
      this.expandedStackIds.clear();
      this._syncStackBarUi();
      await this.queryItems();
      return;
    }
    this.highlightsMode = null;
    this._syncStackBarUi();
    await this.queryStacks();
  }

  async setStackModeKind(kind) {
    const norm = kind === "burst" ? "burst" : "visual";
    if (this.stackConfig.mode === norm && this.stackMode) return;
    this.stackConfig.mode = norm;
    this._persistSetting({ library_stack_mode: norm });
    this._syncStackBarUi();
    if (this.stackMode) {
      await this.queryStacks();
    }
  }

  async queryStacks() {
    this._cancelPendingGridChunks();
    this.timeTravel = null;
    this.highlightsMode = null;
    this.loadingQuery = true;
    const epoch = ++this._queryEpoch;
    const f = this.filters;
    const payload = {
      mode: this.stackConfig.mode || "visual",
      stack_sensitivity: this.stackConfig.stack_sensitivity || "balanced",
      time_window_sec: Number(this.stackConfig.time_window_sec || 300),
      min_stack_size: 2,
      only_stacks: Boolean(this.stackConfig.only_stacks),
      sort: f.sort || "date_desc",
      include_offline: Boolean(f.include_offline),
      semantic: Boolean(f.semantic),
      sensitivity: f.sensitivity || "balanced",
      pair_raw_jpeg: Boolean(this.pairRawJpeg),
    };
    if (f.q.trim()) payload.q = f.q.trim();
    const selRoots = this._getSelectedRootIds();
    if (selRoots.length === 1) payload.root_id = Number(selRoots[0]);
    else if (selRoots.length > 1) payload.root_ids = selRoots;
    if (f.year !== null) payload.year = f.year;
    if (f.month !== null) payload.month = f.month;
    if (f.date_from) payload.date_from = f.date_from;
    if (f.date_to) payload.date_to = f.date_to;
    if (f.camera) payload.camera = f.camera;
    if (f.lens) payload.lens = f.lens;
    if (f.place) payload.place = f.place;
    if (f.person) payload.person = f.person;
    if (f.tag) payload.tag = f.tag;
    if (f.is_blink !== null) payload.is_blink = f.is_blink;
    if (f.any_smile !== null) payload.any_smile = f.any_smile;
    if (f.any_eye_contact !== null) payload.any_eye_contact = f.any_eye_contact;
    if (f.clutter_type) payload.clutter_type = f.clutter_type;
    if (f.exposure_status) payload.exposure_status = f.exposure_status;
    if (f.edited_only !== null) payload.edited_only = f.edited_only;
    if (f.collection_id !== null) payload.collection_id = f.collection_id;
    if (f.min_rating !== null) payload.min_rating = f.min_rating;
    if (f.xmp_label) payload.xmp_label = f.xmp_label;
    if (f.survey_mark) payload.survey_mark = f.survey_mark;
    if (f.catalog_status) payload.catalog_status = f.catalog_status;
    if (f.lat_min !== null) payload.lat_min = f.lat_min;
    if (f.lat_max !== null) payload.lat_max = f.lat_max;
    if (f.lon_min !== null) payload.lon_min = f.lon_min;
    if (f.lon_max !== null) payload.lon_max = f.lon_max;

    try {
      const data = await this.apiFetch("/api/library/stacks", {
        method: "POST",
        body: payload,
      });
      if (epoch !== this._queryEpoch) return;
      this._excludedStackCount = Number(data?.excluded_count || 0);
      this._pairedCount = Number(data?.paired_count || 0);
      this.stackData = this._applyUnstackedPathsToStackData(
        data || { entries: [], stack_count: 0, stacked_items: 0, total_items: 0, took_ms: 0 }
      );
      const flat = [];
      for (const entry of Array.isArray(this.stackData.entries) ? this.stackData.entries : []) {
        if (entry.kind === "stack" && Array.isArray(entry.items)) {
          for (const it of entry.items) flat.push(it);
        } else if (entry.item) {
          flat.push(entry.item);
        }
      }
      this.items = flat;
      this.total = flat.length;
      this.tookMs = Number(this.stackData.took_ms || 0);
      if (this.items.length > 0) {
        if (!this.focusedPath || !this.items.some((it) => it.path === this.focusedPath)) {
          this.focusedPath = this.items[0].path || null;
        }
      } else {
        this.focusedPath = null;
      }
      this._syncStackBarUi();
      this.renderGrid();
      this.renderStatusBar();
      this.renderPagination();
      this._updateToolbarButtons();
      this._updateClearFiltersButton();
      if (this.inspectorOpen) {
        this.renderInspector();
      }
    } catch (err) {
      if (epoch !== this._queryEpoch) return;
      this.showToast(`Similar stacking failed: ${err.message}`, "error");
    } finally {
      if (epoch === this._queryEpoch) {
        this.loadingQuery = false;
      }
    }
  }

  toggleStackExpanded(stackId) {
    if (!stackId) return;
    if (this.expandedStackIds.has(stackId)) this.expandedStackIds.delete(stackId);
    else this.expandedStackIds.add(stackId);
    this.renderGrid();
  }

  expandAllStacks() {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    for (const e of entries) {
      if (e.kind === "stack" && e.stack_id) this.expandedStackIds.add(String(e.stack_id));
    }
    this.renderGrid();
  }

  collapseAllStacks() {
    this.expandedStackIds.clear();
    this.renderGrid();
  }

  pinStackCover(stackId, path) {
    if (!stackId || !path) return;
    this._stackCoverOverride.set(String(stackId), String(path));
    this.renderGrid();
    this.showToast("Updated stack cover photo", "success");
  }

  _persistUnstackedPaths() {
    try {
      const arr = [...this._unstackedPaths].slice(-5000);
      localStorage.setItem("glassbox_unstacked_paths", JSON.stringify(arr));
    } catch {
      // Ignore storage errors
    }
  }

  _applyUnstackedPathsToStackData(rawData) {
    const base = rawData || { entries: [], stack_count: 0, stacked_items: 0, total_items: 0, took_ms: 0 };
    if (!this._unstackedPaths || this._unstackedPaths.size === 0 || !Array.isArray(base.entries)) {
      return base;
    }
    const onlyStacks = Boolean(this.stackOnly);
    const nextEntries = [];
    let stackCount = 0;
    let stackedItems = 0;

    for (const entry of base.entries) {
      if (entry.kind !== "stack" || !Array.isArray(entry.items)) {
        nextEntries.push(entry);
        continue;
      }
      const remaining = [];
      const detached = [];
      for (const it of entry.items) {
        const p = String(it?.path || it?.canonical_path || "");
        if (p && this._unstackedPaths.has(p)) {
          detached.push(it);
        } else {
          remaining.push(it);
        }
      }
      if (detached.length === 0) {
        nextEntries.push(entry);
        stackCount++;
        stackedItems += entry.items.length;
        continue;
      }
      if (remaining.length >= 2) {
        const sid = String(entry.stack_id || "");
        if (sid && this._unstackedPaths.has(this._stackCoverOverride.get(sid) || "")) {
          this._stackCoverOverride.delete(sid);
        }
        nextEntries.push({
          ...entry,
          count: remaining.length,
          cover_path: remaining[0]?.path || entry.cover_path,
          items: remaining,
        });
        stackCount++;
        stackedItems += remaining.length;
      } else {
        if (entry.stack_id) {
          this.expandedStackIds.delete(String(entry.stack_id));
          this._stackCoverOverride.delete(String(entry.stack_id));
        }
        if (!onlyStacks) {
          for (const rem of remaining) {
            nextEntries.push({ kind: "single", item: rem });
          }
        }
      }
      if (!onlyStacks) {
        for (const det of detached) {
          nextEntries.push({ kind: "single", item: det });
        }
      }
    }

    return {
      ...base,
      entries: nextEntries,
      stack_count: stackCount,
      stacked_items: stackedItems,
    };
  }

  unstackPhotoFromStack(stackId, path) {
    if (!path || !this.stackData) return;
    const targetPath = String(path);
    this._unstackedPaths.add(targetPath);
    this._persistUnstackedPaths();
    this._excludedStackCount = Math.max(this._excludedStackCount + 1, this._unstackedPaths.size);
    if (stackId && this._stackCoverOverride.get(String(stackId)) === targetPath) {
      this._stackCoverOverride.delete(String(stackId));
    }
    this.stackData = this._applyUnstackedPathsToStackData(this.stackData);
    const flat = [];
    for (const entry of Array.isArray(this.stackData.entries) ? this.stackData.entries : []) {
      if (entry.kind === "stack" && Array.isArray(entry.items)) {
        for (const it of entry.items) flat.push(it);
      } else if (entry.item) {
        flat.push(entry.item);
      }
    }
    this.items = flat;
    this.total = flat.length;
    this._syncStackBarUi();
    this.renderGrid();
    this.renderStatusBar();
    this.showToast(`Detached ${getBasename(targetPath)} from stack`, "info");
    this.apiFetch("/api/library/stacks/unstack", {
      method: "POST",
      body: { path: targetPath },
    })
      .then((res) => {
        if (typeof res?.excluded_count === "number") {
          this._excludedStackCount = Number(res.excluded_count);
          this._syncStackBarUi();
        }
      })
      .catch((err) => {
        this.showToast(`Failed to persist unstack: ${err.message}`, "warning");
      });
  }

  async resetUnstackedPhotos() {
    const prevCount = this._excludedStackCount;
    try {
      const res = await this.apiFetch("/api/library/stacks/unstack", {
        method: "DELETE",
      });
      this._unstackedPaths.clear();
      try {
        localStorage.removeItem("glassbox_unstacked_paths");
      } catch {
        // Ignore storage errors
      }
      this._excludedStackCount = 0;
      this._syncStackBarUi();
      await this.queryStacks();
      const restored = Number(res?.cleared ?? prevCount);
      this.showToast(
        `Restored ${restored} unstacked ${restored === 1 ? "photo" : "photos"} to stacks`,
        "success"
      );
    } catch (err) {
      this.showToast(`Failed to restore unstacked photos: ${err.message}`, "error");
    }
  }

  pickBestInStack(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    if (ordered.length < 2) return;
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    const coverPath = paths[0];
    const restPaths = paths.slice(1);
    const outcome = {
      winnerPaths: this._expandPathsWithPairs([coverPath]),
      sessionPaths: this._expandPathsWithPairs(paths),
      knockedOutPaths: this._expandPathsWithPairs(restPaths),
    };
    this.applySurveyOutcome(outcome);
    this.onBatchSurveyOutcome?.(outcome);
    this.showToast(
      `★ Marked ${getBasename(coverPath)} as Winner and ${restPaths.length} other${restPaths.length === 1 ? "" : "s"} as Rejected`,
      "success"
    );
  }

  autoCullVisibleStacks() {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    const stackEntries = entries.filter((e) => e.kind === "stack");
    const newWinners = [];
    const newLosers = [];
    const affected = new Set();
    let stackCount = 0;

    const planned = [];
    for (const entry of stackEntries) {
      const ordered = this._getOrderedStackItems(entry);
      const paths = ordered.map((it) => String(it?.path || it?.canonical_path || "")).filter(Boolean);
      if (paths.length < 2) continue;
      planned.push(paths);
    }
    if (planned.length === 0) {
      this.showToast("No visible multi-photo stacks to auto-cull", "info");
      return;
    }

    this._lastStackCullSnapshot = {
      winners: [...this.winnerPaths],
      losers: [...this.loserPaths],
    };

    for (const paths of planned) {
      stackCount++;
      const coverExpanded = this._expandPathsWithPairs([paths[0]]);
      const restExpanded = this._expandPathsWithPairs(paths.slice(1));
      for (const cp of coverExpanded) {
        this.winnerPaths.add(cp);
        this.loserPaths.delete(cp);
        newWinners.push(cp);
        affected.add(cp);
      }
      for (const rp of restExpanded) {
        this.loserPaths.add(rp);
        this.winnerPaths.delete(rp);
        newLosers.push(rp);
        affected.add(rp);
      }
    }

    this.onBatchSurveyOutcome?.({
      winnerPaths: newWinners,
      knockedOutPaths: newLosers,
    });
    const prevSnap = this._lastStackCullSnapshot;
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: [...this.winnerPaths], losers: [...this.loserPaths] },
    }).catch((err) => {
      if (prevSnap) {
        this.setSurveyMarks(prevSnap.winners, prevSnap.losers);
      }
      this.renderStatusBar();
      this._syncStackBarUi();
      this.showToast(`Auto-cull save failed: ${err?.message || "request failed"}`, "error");
    });

    if (!this.patchCardsInPlace(affected) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._syncStackBarUi();
    this.loadFacets();
    this.showToast(
      `Auto-culled ${stackCount} stack${stackCount === 1 ? "" : "s"}: ${newWinners.length} ★ Winner${newWinners.length === 1 ? "" : "s"}, ${newLosers.length} Reject${newLosers.length === 1 ? "" : "s"} (Ctrl+Z to undo)`,
      "success"
    );
  }

  undoAutoCullStacks() {
    if (!this._lastStackCullSnapshot) return false;
    const snap = this._lastStackCullSnapshot;
    this._lastStackCullSnapshot = null;
    this.setSurveyMarks(snap.winners, snap.losers);
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: snap.winners, losers: snap.losers },
    }).catch(() => {});
    this._syncStackBarUi();
    this.loadFacets();
    this.showToast("Undid Auto-Cull Stacks — restored previous Winner/Reject marks", "info");
    return true;
  }

  openStackInSurvey(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (paths.length < 2) return;
    this.onOpenSurvey?.(paths, `Similar Stack (${paths.length} photos)`);
  }

  compareStackTop2(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (paths.length < 2) return;
    this.onComparePair?.(paths);
  }

  toggleSelectStack(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (!paths.length) return;
    const allSelected = paths.every((p) => this.selectedPaths.has(p));
    if (allSelected) {
      for (const p of paths) this.selectedPaths.delete(p);
    } else {
      for (const p of paths) this.selectedPaths.add(p);
    }
    if (!this.patchCardsInPlace(paths) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  _appendGridItems(newItems, startIdx) {
    if (this._shouldVirtualizeGrid()) {
      this._cancelPendingGridChunks();
      this._ensureGridDelegatedEvents();
      if (!this._virtualGrid.active) {
        this._activateVirtualGrid();
      }
      this._renderVirtualWindow(true);
      return;
    }
    const gridContainer = this.el.grid?.querySelector(".library-grid");
    if (!gridContainer) {
      this.renderGrid();
      return;
    }
    this._ensureGridDelegatedEvents();
    if (this._hasPendingGridChunks()) {
      const pendingStart = this._pendingChunkCursor;
      const pendingEnd = Math.min(startIdx, this._pendingChunkTargetLen, this.items.length);
      this._cancelPendingGridChunks();
      if (pendingEnd > pendingStart) {
        const pendingSlice = this.items.slice(pendingStart, pendingEnd);
        gridContainer.insertAdjacentHTML("beforeend", this._renderCardsHtml(pendingSlice, pendingStart));
      }
    }
    if (!Array.isArray(newItems) || !newItems.length) return;
    const CHUNK_THRESHOLD = 240;
    if (newItems.length <= CHUNK_THRESHOLD) {
      gridContainer.insertAdjacentHTML("beforeend", this._renderCardsHtml(newItems, startIdx));
      return;
    }
    const firstBatch = newItems.slice(0, CHUNK_THRESHOLD);
    gridContainer.insertAdjacentHTML("beforeend", this._renderCardsHtml(firstBatch, startIdx));
    this._scheduleRemainingGridChunks(startIdx + firstBatch.length, startIdx + newItems.length, this._renderSeq);
  }

  toggleSelectPath(path) {
    if (!path) return;
    if (this.selectedPaths.has(path)) this.selectedPaths.delete(path);
    else this.selectedPaths.add(path);
    this._lastSelectedPath = path;
    this.patchCardInPlace(path);
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  setSurveyMarks(winnerPaths = [], loserPaths = []) {
    const affected = new Set([...this.winnerPaths, ...this.loserPaths]);
    this.winnerPaths = new Set(
      Array.isArray(winnerPaths) || winnerPaths instanceof Set ? [...winnerPaths].filter(Boolean) : []
    );
    this.loserPaths = new Set(
      Array.isArray(loserPaths) || loserPaths instanceof Set ? [...loserPaths].filter(Boolean) : []
    );
    for (const p of this.winnerPaths) affected.add(p);
    for (const p of this.loserPaths) affected.add(p);
    if (this.items.length > 0 && affected.size > 0) {
      if (!this.patchCardsInPlace(affected) && !this._hasPendingGridChunks()) {
        const hasRelevantItem = [...affected].some((p) => this.items.some((it) => it && it.path === p));
        if (hasRelevantItem) {
          this.renderGrid();
        }
      }
      this.renderStatusBar();
      this._updateToolbarButtons();
    }
    this.renderFacets();
  }

  applySurveyOutcome({ path = null, isKnockedOut = null, winnerPath = null, winnerPaths = null, sessionPaths = null, knockedOutPaths = null } = {}) {
    const affected = new Set();
    if (path && isKnockedOut !== null) {
      affected.add(path);
      if (isKnockedOut) {
        this.loserPaths.add(path);
        this.selectedPaths.add(path);
        this.winnerPaths.delete(path);
      } else {
        this.loserPaths.delete(path);
        this.selectedPaths.delete(path);
      }
    }
    if (Array.isArray(sessionPaths) && sessionPaths.length > 0) {
      const winnerSet = new Set();
      if (winnerPath) winnerSet.add(winnerPath);
      if (Array.isArray(winnerPaths)) {
        for (const wp of winnerPaths) {
          if (wp) winnerSet.add(wp);
        }
      }
      const knockedSet = Array.isArray(knockedOutPaths) ? new Set(knockedOutPaths) : null;
      for (const p of sessionPaths) {
        if (!p) continue;
        affected.add(p);
        if (winnerSet.has(p)) {
          this.winnerPaths.add(p);
          this.loserPaths.delete(p);
          this.selectedPaths.delete(p);
        } else {
          if (this.winnerPaths.has(p)) {
            this.winnerPaths.delete(p);
          }
          if (knockedSet) {
            if (knockedSet.has(p)) {
              this.loserPaths.add(p);
              this.selectedPaths.add(p);
            } else {
              this.loserPaths.delete(p);
              this.selectedPaths.delete(p);
            }
          }
        }
      }
    }
    if (this.items.length > 0) {
      if (!affected.size) {
        this.renderGrid();
      } else if (!this.patchCardsInPlace(affected) && !this._hasPendingGridChunks()) {
        const hasRelevantItem = [...affected].some((p) => this.items.some((it) => it && it.path === p));
        if (hasRelevantItem) {
          this.renderGrid();
        }
      }
      this.renderStatusBar();
      this._updateToolbarButtons();
    }
    this.renderFacets();
  }

  renderPagination() {
    if (!this.el.pagination) return;
    if (this.highlightsMode || this.stackMode || this.total <= this.pageLimit) {
      this.el.pagination.innerHTML = "";
      return;
    }
    if (this.showAllMode) {
      const shown = this.items.length;
      const hasMore = shown < this.total;
      const label = hasMore
        ? `Showing ${shown.toLocaleString()} of ${this.total.toLocaleString()} (scroll for more)`
        : `Showing all ${shown.toLocaleString()} photos`;
      this.el.pagination.innerHTML = `
        <span class="lib-page-label">${escHtml(label)}</span>
        ${hasMore ? `<button type="button" class="btn btn-secondary btn-xs" id="btn-lib-load-more" ${this.loadingMore ? "disabled" : ""}>${this.loadingMore ? "Loading…" : "Load More"}</button>` : ""}
        <span class="lib-page-sep" aria-hidden="true"></span>
        <button type="button" class="btn btn-secondary btn-xs active" id="btn-lib-show-all-toggle" aria-pressed="true" title="Switch back to ${this.pageLimit} photos per page">Pages (${this.pageLimit})</button>
      `;
      this.el.pagination.querySelector("#btn-lib-load-more")?.addEventListener("click", () => {
        this.loadMoreShowAll();
      });
      this.el.pagination.querySelector("#btn-lib-show-all-toggle")?.addEventListener("click", () => {
        this.setShowAllMode(false);
      });
      return;
    }

    const pageNum = Math.floor(this.filters.offset / this.filters.limit) + 1;
    const totalPages = Math.max(1, Math.ceil(this.total / this.filters.limit));
    this.el.pagination.innerHTML = `
      <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-prev" ${this.filters.offset <= 0 ? "disabled" : ""}>&larr; Prev</button>
      <span class="lib-page-label">Page ${pageNum} of ${totalPages}</span>
      <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-next" ${this.filters.offset + this.filters.limit >= this.total ? "disabled" : ""}>Next &rarr;</button>
      <span class="lib-page-sep" aria-hidden="true"></span>
      <button type="button" class="btn btn-secondary btn-xs" id="btn-lib-show-all-toggle" aria-pressed="false" title="Show all photos continuously while scrolling (loads ${this.showAllBatchSize} per batch)">Show All (${this.total.toLocaleString()})</button>
    `;

    this.el.pagination.querySelector("#btn-lib-prev")?.addEventListener("click", () => {
      this.filters.offset = Math.max(0, this.filters.offset - this.filters.limit);
      this.queryItems();
    });
    this.el.pagination.querySelector("#btn-lib-next")?.addEventListener("click", () => {
      if (this.filters.offset + this.filters.limit < this.total) {
        this.filters.offset += this.filters.limit;
        this.queryItems();
      }
    });
    this.el.pagination.querySelector("#btn-lib-show-all-toggle")?.addEventListener("click", () => {
      this.setShowAllMode(true);
    });
  }

  openSurveyFromSelection() {
    let paths = [...this.selectedPaths].slice(0, 180);
    if (!paths.length) {
      paths = this.items
        .filter((it) => it?.path && String(it.media_type || "image").toLowerCase() !== "video")
        .slice(0, 180)
        .map((it) => it.path);
    }
    if (!paths.length) {
      this.showToast("No photos available to open in Survey View.", "info");
      return;
    }
    this.onOpenSurvey?.(paths, `Library Survey (${paths.length} photos)`);
  }

  openPhotobookFromSelection() {
    if (this.selectedPaths.size > 0) {
      this.onOpenPhotobook?.({ paths: [...this.selectedPaths], collectionId: null });
      return;
    }
    if (this.filters.collection_id !== null) {
      this.onOpenPhotobook?.({ paths: [], collectionId: this.filters.collection_id });
      return;
    }
    const onlinePaths = this.items
      .filter((it) => it?.path && !it.is_offline && String(it.media_type || "image").toLowerCase() !== "video")
      .map((it) => it.path);
    this.onOpenPhotobook?.({ paths: onlinePaths, collectionId: null });
  }

  openGalleryExportFromSelection() {
    if (this.selectedPaths.size > 0) {
      const paths = [...this.selectedPaths];
      this.onOpenGalleryExport?.({
        paths,
        collectionId: null,
        scope: "paths",
        scopeLabel: `${paths.length} selected photo${paths.length === 1 ? "" : "s"}`,
      });
      return;
    }
    if (this.filters.collection_id !== null) {
      const activeCol = this.collections.find(
        (c) => String(c.id) === String(this.filters.collection_id)
      );
      const colName = String(activeCol?.name || "").trim();
      this.onOpenGalleryExport?.({
        paths: [],
        collectionId: this.filters.collection_id,
        collectionName: colName,
        scope: "collection",
        scopeLabel: colName ? `Album: ${colName}` : `Album #${this.filters.collection_id}`,
        defaultTitle: colName || "Photo Selection",
      });
      return;
    }
    const onlinePaths = this.items
      .filter((it) => it?.path && !it.is_offline && String(it.media_type || "image").toLowerCase() !== "video")
      .slice(0, 200)
      .map((it) => it.path);
    if (this.filters.survey_mark === "winner") {
      this.onOpenGalleryExport?.({
        paths: onlinePaths,
        collectionId: null,
        scope: "winners",
        scopeLabel: "★ Winners",
        defaultTitle: "Winners Selection",
      });
      return;
    }
    this.onOpenGalleryExport?.({
      paths: onlinePaths,
      collectionId: null,
      scope: "paths",
      scopeLabel: `${onlinePaths.length} visible photo${onlinePaths.length === 1 ? "" : "s"}`,
    });
  }

  openVlmFilterFromSelection() {
    let candidatePaths = [];
    if (this.selectedPaths.size > 0) {
      candidatePaths = [...this.selectedPaths].slice(0, 24);
    } else {
      candidatePaths = this.items
        .filter((it) => it?.path && !it.is_offline && String(it.media_type || "image").toLowerCase() !== "video")
        .slice(0, 20)
        .map((it) => it.path);
    }
    this.onOpenVlmFilter?.(candidatePaths);
  }

  selectPaths(paths) {
    const affected = new Set(this.selectedPaths);
    this.selectedPaths.clear();
    for (const p of Array.isArray(paths) ? paths : []) {
      if (p) {
        const sp = String(p);
        this.selectedPaths.add(sp);
        affected.add(sp);
      }
    }
    if (affected.size > 0 && !this.patchCardsInPlace(affected) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  async runHighlights(opts = {}) {
    if (this.stackMode) {
      this.stackMode = false;
      this.stackData = null;
      this.expandedStackIds.clear();
      this._syncStackBarUi();
    }
    const f = this.filters;
    const payload = {
      count: Math.max(1, Math.min(200, Math.round(Number(opts.count ?? 25)))),
      diversity: Math.max(0, Math.min(1, Number(opts.diversity ?? 0.5))),
      exclude_blinks: opts.exclude_blinks !== false,
      exclude_blurry: opts.exclude_blurry !== false,
      exclude_documents: opts.exclude_documents !== false,
      aesthetic_weight: Number(opts.aesthetic_weight ?? 0.15),
      personal_taste_weight: Math.max(0, Math.min(0.5, Number(opts.personal_taste_weight ?? 0))),
      include_offline: Boolean(f.include_offline),
      semantic: Boolean(f.semantic),
      sensitivity: f.sensitivity || "balanced",
      pair_raw_jpeg: Boolean(this.pairRawJpeg),
    };
    if (f.q.trim()) payload.q = f.q.trim();
    const selRoots = this._getSelectedRootIds();
    if (selRoots.length === 1) payload.root_id = Number(selRoots[0]);
    if (selRoots.length > 0) payload.root_ids = selRoots.map((id) => Number(id));
    if (f.year !== null) payload.year = f.year;
    if (f.month !== null) payload.month = f.month;
    if (f.camera) payload.camera = f.camera;
    if (f.lens) payload.lens = f.lens;
    if (f.place) payload.place = f.place;
    if (f.person) payload.person = f.person;
    if (f.tag) payload.tag = f.tag;
    if (f.collection_id !== null) payload.collection_id = f.collection_id;
    if (f.min_rating !== null) payload.min_rating = f.min_rating;
    if (f.xmp_label) payload.xmp_label = f.xmp_label;
    if (f.lat_min !== null) payload.lat_min = f.lat_min;
    if (f.lat_max !== null) payload.lat_max = f.lat_max;
    if (f.lon_min !== null) payload.lon_min = f.lon_min;
    if (f.lon_max !== null) payload.lon_max = f.lon_max;

    const data = await this.apiFetch("/api/library/highlights", {
      method: "POST",
      body: payload,
    });
    this.timeTravel = null;
    this.items = Array.isArray(data?.items) ? data.items : [];
    this.total = Number(data?.total ?? this.items.length);
    this.tookMs = Number(data?.took_ms ?? 0);
    this.parsedSources = [];
    this.parsedSummary = "";
    this.highlightsMode = {
      total: this.total,
      candidateCount: Number(data?.candidate_count ?? this.total),
      tookMs: this.tookMs,
    };
    this.filters.offset = 0;
    this.setViewMode("grid");
    this.renderGrid();
    this.renderStatusBar();
    this.renderPagination();
    this._updateToolbarButtons();
    return data;
  }

  filterByRootId(rootId) {
    this.highlightsMode = null;
    this._setSelectedRootIds(rootId !== null && rootId !== undefined ? [String(rootId)] : []);
    this.filters.offset = 0;
    this.setViewMode("grid");
    this.loadTimeline();
    this.loadFacets();
    this.queryItems();
  }

  filterByExtOrMediaType(ext) {
    this.highlightsMode = null;
    const clean = String(ext || "").trim();
    if (!clean) return;
    this.filters.q = clean;
    if (this.el.searchInput) this.el.searchInput.value = clean;
    this.filters.offset = 0;
    this.setViewMode("grid");
    this.renderFacets();
    this.queryItems();
  }

  filterByGear({ kind, value }) {
    this.highlightsMode = null;
    if (kind === "camera") this.filters.camera = value;
    else this.filters.lens = value;
    this.filters.offset = 0;
    this.setViewMode("grid");
    this.renderFacets();
    this.queryItems();
  }

  filterByPersonName(name) {
    this.highlightsMode = null;
    if (!name) return;
    this.filters.person = String(name);
    this.filters.offset = 0;
    this.setViewMode("grid");
    this.renderFacets();
    this.queryItems();
  }

  async openPersonEvolution(person) {
    const pid = String(person?.person_id || person?.id || person?.name || "").trim();
    const pname = String(person?.name || pid || "Person").trim();
    if (!pid) return;
    this.setViewMode("grid");
    const t0 = performance.now();
    try {
      const data = await this.apiFetch(
        `/api/library/time-travel/person/${encodeURIComponent(pid)}?include_offline=${this.filters.include_offline ? "true" : "false"}`
      );
      const items = Array.isArray(data?.items) ? data.items : [];
      this.timeTravel = {
        mode: "person",
        title: `Yearly Evolution: ${data?.person_name || pname}`,
        totalPhotos: Number(data?.total_photos || items.length),
      };
      this.items = items;
      this.total = items.length;
      this.tookMs = Math.max(1, performance.now() - t0);
      this.semanticUsed = false;
      this.focusedPath = items.length ? items[0].path : null;
      this.renderGrid();
      this.renderStatusBar();
      this.renderPagination();
      this._updateToolbarButtons();
      if (this.inspectorOpen) this.renderInspector();
      if (!items.length) {
        this.showToast(`No dated Library photos found for "${pname}". Sync Library first.`, "info");
      } else {
        this.showToast(
          `Yearly Evolution: ${items.length} year${items.length === 1 ? "" : "s"} for ${data?.person_name || pname}.`,
          "success"
        );
      }
    } catch (err) {
      this.showToast(`Yearly Evolution failed: ${err.message}`, "error");
    }
  }

  async openLocationTimeTravel(lat, lon, label = "Spot", radiusM = 250) {
    const latNum = Number(lat);
    const lonNum = Number(lon);
    if (!Number.isFinite(latNum) || !Number.isFinite(lonNum)) return;
    this.setViewMode("grid");
    const t0 = performance.now();
    try {
      const params = new URLSearchParams({
        lat: String(latNum),
        lon: String(lonNum),
        radius_m: String(radiusM),
        include_offline: this.filters.include_offline ? "true" : "false",
      });
      const data = await this.apiFetch(`/api/library/time-travel/location?${params.toString()}`);
      const items = Array.isArray(data?.items) ? data.items : [];
      this.timeTravel = {
        mode: "location",
        title: `Then & Now: ${label} (${Math.round(Number(data?.radius_m || radiusM))} m)`,
        totalPhotos: Number(data?.total_photos || items.length),
      };
      this.items = items;
      this.total = items.length;
      this.tookMs = Math.max(1, performance.now() - t0);
      this.semanticUsed = false;
      this.focusedPath = items.length ? items[0].path : null;
      this.renderGrid();
      this.renderStatusBar();
      this.renderPagination();
      this._updateToolbarButtons();
      if (this.inspectorOpen) this.renderInspector();
      if (!items.length) {
        this.showToast(`No photos found within ${radiusM} m of ${label}.`, "info");
      } else {
        this.showToast(
          `Then & Now: ${items.length} period${items.length === 1 ? "" : "s"} across ${Number(data?.total_photos || 0)} photo(s) at ${label}.`,
          "success"
        );
      }
    } catch (err) {
      this.showToast(`Location Time Travel failed: ${err.message}`, "error");
    }
  }

  copySelectionToFolder() {
    let paths = [...this.selectedPaths];
    if (!paths.length) {
      paths = this.items.filter((it) => it?.path && !it.is_offline).map((it) => it.path);
    }
    if (!paths.length) {
      this.showToast("No online Library photos available to copy.", "info");
      return;
    }
    this.onCopyToFolder?.(paths);
  }

  batchRenameSelection() {
    let paths = [...this.selectedPaths];
    if (!paths.length) {
      paths = this.items.filter((it) => it?.path && !it.is_offline).map((it) => it.path);
    }
    if (!paths.length) {
      this.showToast("No online Library photos available to rename.", "info");
      return;
    }
    this.onBatchRename?.(paths);
  }

  sendSelectionToSession() {
    const folders = [];
    const seen = new Set();
    const pushDir = (dir) => {
      const clean = String(dir || "").trim();
      if (!clean || seen.has(clean.toLowerCase())) return;
      seen.add(clean.toLowerCase());
      folders.push(clean);
    };

    if (this.selectedPaths.size > 0) {
      for (const p of this.selectedPaths) {
        pushDir(getParentDir(p));
      }
    } else if (this._getSelectedRootIds().length > 0) {
      const selSet = new Set(this._getSelectedRootIds());
      for (const r of this.roots) {
        if (selSet.has(String(r.id)) && r?.path) pushDir(r.path);
      }
    } else {
      for (const r of this.roots) {
        if (r?.path && !r.is_offline) pushDir(r.path);
      }
    }

    if (!folders.length) {
      this.showToast("Select library photos or add an online folder first.", "info");
      return;
    }
    this.onSendToSession?.(folders);
  }

  async startOcrBatchScan() {
    if (this.ocrRunning) return;
    let paths = [...this.selectedPaths];
    if (!paths.length) {
      paths = this.items.filter((it) => it?.path && !it.is_offline).map((it) => it.path);
    }
    if (!paths.length) {
      this.showToast("No online Library photos available for OCR scanning.", "info");
      return;
    }
    try {
      const res = await this.apiFetch("/api/ocr/scan-batch", {
        method: "POST",
        body: { paths, source: "library" },
      });
      this.ocrRunning = true;
      this._updateToolbarButtons();
      this.showToast(`Started offline OCR scan on ${Number(res?.total ?? paths.length)} photo(s)…`, "info");
      this._startOcrPolling();
    } catch (err) {
      this.showToast(`OCR batch scan failed: ${err.message}`, "error");
    }
  }

  _startOcrPolling() {
    if (this.ocrPollTimer) clearInterval(this.ocrPollTimer);
    this.pollOcrStatus();
    this.ocrPollTimer = setInterval(() => this.pollOcrStatus(), 900);
  }

  _stopOcrPolling() {
    if (this.ocrPollTimer) {
      clearInterval(this.ocrPollTimer);
      this.ocrPollTimer = null;
    }
  }

  async pollOcrStatus() {
    try {
      const st = await this.apiFetch("/api/ocr/status");
      const wasRunning = this.ocrRunning;
      this.ocrRunning = Boolean(st?.running);
      this._updateToolbarButtons();
      if (!this.ocrRunning && wasRunning) {
        this._stopOcrPolling();
        const processed = Number(st?.processed ?? 0);
        const found = Number(st?.found_text ?? 0);
        this.showToast(
          `OCR scan complete: extracted text from ${found} of ${processed} photo(s). Try text:<word> search!`,
          "success"
        );
        await this.queryItems();
      }
    } catch {
      this._stopOcrPolling();
      this.ocrRunning = false;
      this._updateToolbarButtons();
    }
  }

  async startVideoSceneIndex() {
    if (this.videoIndexRunning) return;
    const paths = [...this.selectedPaths];
    try {
      const res = await this.apiFetch("/api/video/index-scenes", {
        method: "POST",
        body: { paths, interval_sec: 8.0, max_frames: 30 },
      });
      this.videoIndexRunning = true;
      this._updateToolbarButtons();
      this.showToast(
        `Indexing multi-scene video keyframes (${Number(res?.total ?? 0)} video(s))…`,
        "info"
      );
      this._startVideoIndexPolling();
    } catch (err) {
      this.showToast(`Video scene indexing failed: ${err.message}`, "error");
    }
  }

  _startVideoIndexPolling() {
    if (this.videoIndexPollTimer) clearInterval(this.videoIndexPollTimer);
    this.pollVideoIndexStatus();
    this.videoIndexPollTimer = setInterval(() => this.pollVideoIndexStatus(), 950);
  }

  _stopVideoIndexPolling() {
    if (this.videoIndexPollTimer) {
      clearInterval(this.videoIndexPollTimer);
      this.videoIndexPollTimer = null;
    }
  }

  async pollVideoIndexStatus() {
    try {
      const st = await this.apiFetch("/api/video/index-status");
      const wasRunning = this.videoIndexRunning;
      this.videoIndexRunning = Boolean(st?.running);
      this._updateToolbarButtons();
      if (!this.videoIndexRunning && wasRunning) {
        this._stopVideoIndexPolling();
        if (st?.error) {
          this.showToast(`Video indexing error: ${st.error}`, "error");
        } else {
          const proc = Number(st?.processed ?? 0);
          const frames = Number(st?.frames_indexed ?? 0);
          this.showToast(
            `Indexed ${frames.toLocaleString()} keyframes across ${proc.toLocaleString()} video(s). Enable AI Search to find specific video scenes!`,
            "success"
          );
          await this.queryItems();
        }
      }
    } catch {
      this._stopVideoIndexPolling();
      this.videoIndexRunning = false;
      this._updateToolbarButtons();
    }
  }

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

  setFocusedPath(path) {
    if (!path) return;
    this.focusedPath = path;
    const focusedItem = this.items.find((it) => it.path === path) || null;
    if (focusedItem) this._broadcastInspectorFocus(focusedItem);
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
      this.el.grid.querySelectorAll(".lib-card").forEach((card) => {
        if ((card.getAttribute("data-lib-path") ?? card.dataset?.libPath) === path) {
          card.classList.add("is-focused");
        }
      });
    }
    if (this.inspectorOpen) {
      this.renderInspector();
    }
  }

  renderInspector() {
    const panel = this.el.inspectorPanel;
    if (!panel || !this.inspectorOpen) return;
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

    if (imgEl) {
      const onLoaded = () => {
        if (this._inspectorRenderToken !== token) return;
        if (this.inspectorShowHistogram && histCanvas) {
          renderProHistogram(imgEl, histCanvas, histBadge);
        }
        if (this.inspectorShowPeaking && peakingCanvas) {
          this._drawInspectorPeaking(imgEl, peakingCanvas);
        }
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
    }

    // Enrich EXIF live (shutter speed, exact software, lens, DateTimeOriginal) when online
    if (!item.is_offline && !isVideo) {
      this._loadInspectorExif(path, token);
    }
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
