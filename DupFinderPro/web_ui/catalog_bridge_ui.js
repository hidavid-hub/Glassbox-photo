/**
 * GlassBox Photo — Universal Photo Catalog Bridge Controller (Zero-Build ES Module)
 *
 * Manages Lightroom Classic (.lrcat) & darktable (library.db) provider switching,
 * catalog auto-detection, connection/disconnection/refresh, companion plugin/Lua bridge
 * installation, Catalog vs. Disk audit fetching, and the Catalog Export Actions modal.
 *
 * Strict CSP compliant: zero inline event handlers, zero window.alert/confirm/prompt.
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  getFileBasename as defaultGetFileBasename,
  renderCatalogPillsHtml as defaultRenderCatalogPillsHtml,
  showToast as defaultShowToast,
} from "./utils.js";

/**
 * Create the Universal Photo Catalog Bridge controller.
 *
 * @param {object} deps
 * @param {object} deps.el - Shared DOM element map from app.js
 * @param {object} deps.state - Shared application state from app.js
 * @param {Function} [deps.apiFetch] - JSON API fetch helper
 * @param {Function} [deps.showToast] - Toast notification helper
 * @param {Function} [deps.escapeHtml] - HTML escaping helper
 * @param {Function} [deps.getFileBasename] - Basename extraction helper
 * @param {Function} [deps.renderCatalogPillsHtml] - Catalog badge pill HTML renderer
 * @param {Function} [deps.setActionBusy] - Toggles global action busy state
 * @param {Function} [deps.saveSettingsPatch] - Persists settings patch to backend
 * @param {Function} [deps.fetchResults] - Refreshes duplicate scan results
 * @param {Function} [deps.fetchVaultCount] - Refreshes recovery vault badge count
 * @param {Function} [deps.getVisibleSets] - Returns currently visible result sets
 * @param {Function} [deps.getBestMetaForSet] - Resolves best keeper meta for a set
 * @param {Function} [deps.updateSelectionUI] - Syncs selection toolbar & button states
 * @param {Function} [deps.refreshDashboardView] - Refreshes dashboard overview view
 * @param {Function} [deps.onCatalogUpdated] - Optional callback when catalog state/audit updates
 * @param {object|null} [deps.libraryView] - Optional LibraryView instance
 * @param {Function|null} [deps.getLibraryView] - Lazy getter for LibraryView (avoids TDZ)
 * @param {Function|null} [deps.closeOtherOverlays] - Closes competing modals/overlays
 * @param {Function|null} [deps.closeSettingsPopover] - Closes settings popover
 */
export function createCatalogBridgeController({
  el,
  state,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  escapeHtml = defaultEscapeHtml,
  getFileBasename = defaultGetFileBasename,
  renderCatalogPillsHtml = defaultRenderCatalogPillsHtml,
  setActionBusy = null,
  saveSettingsPatch = null,
  fetchResults = null,
  fetchVaultCount = null,
  getVisibleSets = null,
  getBestMetaForSet = null,
  updateSelectionUI = null,
  refreshDashboardView = null,
  onCatalogUpdated = null,
  onCatalogPreviewRefresh = null,
  libraryView = null,
  getLibraryView = null,
  closeOtherOverlays = null,
  closeSettingsPopover = null,
}) {
  let catalogStatusRequestSeq = 0;
  let catalogAuditRequestSeq = 0;
  let _eventsBound = false;

  function resolveLibraryView() {
    if (typeof getLibraryView === "function") {
      try {
        return getLibraryView() || null;
      } catch {
        return null;
      }
    }
    return libraryView || null;
  }

  function notifyDashboardIfActive() {
    if (state?.activeTab !== "dashboard") return;
    if (typeof refreshDashboardView === "function") {
      refreshDashboardView();
    } else if (typeof onCatalogUpdated === "function") {
      onCatalogUpdated();
    }
  }

  function resolveBestMetaForSet(dupSet) {
    if (typeof getBestMetaForSet === "function") {
      return getBestMetaForSet(dupSet);
    }
    const metas = Array.isArray(dupSet?.metas) ? dupSet.metas : [];
    if (!metas.length) return null;
    const idx = Number(dupSet?.best_index);
    if (Number.isInteger(idx) && idx >= 0 && idx < metas.length) {
      return metas[idx];
    }
    return metas[0] || null;
  }

  function normalizeCatalogProvider(provider) {
    return String(provider || "").trim().toLowerCase() === "darktable" ? "darktable" : "lightroom";
  }

  function getCatalogProviderMeta(provider = state.catalogProvider) {
    const norm = normalizeCatalogProvider(provider);
    if (norm === "darktable") {
      return {
        id: "darktable",
        label: "darktable",
        shortLabel: "DT",
        fileLabel: "library.db",
        connectText: "Connect library.db…",
        sendText: "Send to DT",
        sendTitle: "Export Rejects, Picks, Groups & AI Tags to darktable",
        pluginFolderText: "Lua Script Folder",
        pluginFolderTitle: "Open darktable companion Lua script folder",
        detectTitle: "Auto-detect local darktable (library.db) catalogs",
        importHint: "run the GlassBox Photo Lua script in darktable",
      };
    }
    return {
      id: "lightroom",
      label: "Lightroom Classic",
      shortLabel: "LR",
      fileLabel: ".lrcat",
      connectText: "Connect .lrcat…",
      sendText: "Send to LR",
      sendTitle: "Export Rejects, Picks, Groups & AI Tags to Lightroom Classic",
      pluginFolderText: "Plugin Folder",
      pluginFolderTitle: "Open Lightroom Classic companion plugin folder",
      detectTitle: "Auto-detect local Lightroom Classic (.lrcat) catalogs",
      importHint: "run 'Import Rejects' in Lightroom Classic",
    };
  }

  function updateCatalogProviderLabels() {
    const meta = getCatalogProviderMeta(state.catalogProvider);
    if (el.catalogProviderControl) {
      el.catalogProviderControl.querySelectorAll("[data-catalog-provider]").forEach((btn) => {
        const active = btn.dataset.catalogProvider === meta.id;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
    }
    if (el.btnLrConnect) {
      el.btnLrConnect.textContent = meta.connectText;
    }
    if (el.btnLrDetect) {
      el.btnLrDetect.title = meta.detectTitle;
    }
    if (el.btnLrPluginFolder) {
      el.btnLrPluginFolder.textContent = meta.pluginFolderText;
      el.btnLrPluginFolder.title = meta.pluginFolderTitle;
    }
    if (el.btnInstallDtBridge) {
      el.btnInstallDtBridge.classList.toggle("hidden", meta.id !== "darktable");
    }
    if (el.btnSendLightroom) {
      el.btnSendLightroom.textContent = meta.sendText;
      el.btnSendLightroom.title = meta.sendTitle;
    }
    const lib = resolveLibraryView();
    if (lib?.syncCatalogButton) {
      lib.syncCatalogButton({
        connected: Boolean(state.lightroom?.connected),
        label: meta.sendText,
        title: meta.sendTitle,
      });
    }
  }

  function hideDetectedLightroomCatalogs() {
    if (!el.lrDetectedList) return;
    el.lrDetectedList.innerHTML = "";
    el.lrDetectedList.classList.add("hidden");
  }

  function updateLightroomUI() {
    const lr = state.lightroom || { connected: false, catalogPath: "", photoCount: 0, ratedCount: 0, pendingRejects: 0 };
    const meta = getCatalogProviderMeta(state.catalogProvider);
    updateCatalogProviderLabels();
    if (el.lrStatusText) {
      const pendingSuffix = lr.pendingRejects > 0 ? ` · ${lr.pendingRejects.toLocaleString()} pending rejects` : "";
      if (lr.connected) {
        el.lrStatusText.textContent = `Connected · ${lr.photoCount.toLocaleString()} photos · ${lr.ratedCount.toLocaleString()} rated${pendingSuffix}`;
        el.lrStatusText.title = lr.catalogPath || `${meta.label} catalog connected`;
      } else {
        el.lrStatusText.textContent = `Not connected${pendingSuffix}`;
        el.lrStatusText.title = "";
      }
    }
    if (el.btnCatalogRefresh) {
      el.btnCatalogRefresh.disabled = !lr.connected;
      el.btnCatalogRefresh.classList.toggle("hidden", !lr.connected);
    }
    el.btnLrDisconnect?.classList.toggle("hidden", !lr.connected);
    if (el.catalogPreviewCacheHint) {
      const pc = lr.previewCache;
      if (!lr.connected || !pc) {
        el.catalogPreviewCacheHint.textContent = "";
        el.catalogPreviewCacheHint.classList.add("hidden");
      } else if (pc.available) {
        el.catalogPreviewCacheHint.textContent = `Preview cache ready (${meta.label}): ${pc.cache_path || "detected"}`;
        el.catalogPreviewCacheHint.classList.remove("hidden");
      } else {
        el.catalogPreviewCacheHint.textContent = pc.provider === "darktable"
          ? "No darktable mipmap cache found next to library.db — falling back to original/RAW preview."
          : "No Lightroom Previews.lrdata found beside catalog — falling back to original/RAW preview.";
        el.catalogPreviewCacheHint.classList.remove("hidden");
      }
    }
    if (typeof updateSelectionUI === "function") {
      updateSelectionUI();
    }
  }

  function applyLightroomStatus(data) {
    const connected = Boolean(data?.connected);
    const photoCount = Number(data?.photo_count ?? data?.photos_count ?? data?.total_photos ?? 0) || 0;
    const ratedCount = Number(data?.rated_count ?? data?.rated_photos ?? 0) || 0;
    const pendingRejects = Number(data?.pending_rejects ?? 0) || 0;
    const catalogPath = typeof data?.catalog_path === "string"
      ? data.catalog_path
      : (typeof data?.path === "string" ? data.path : "");
    const previewCache = (data && typeof data.preview_cache === "object" && data.preview_cache !== null)
      ? data.preview_cache
      : null;
    state.lightroom = { connected, catalogPath, photoCount, ratedCount, pendingRejects, previewCache };
    updateLightroomUI();
  }

  async function fetchCatalogStatus() {
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const reqId = ++catalogStatusRequestSeq;
    try {
      const res = await apiFetch(`/api/catalog/status?provider=${encodeURIComponent(provider)}`);
      if (reqId !== catalogStatusRequestSeq) return;
      if (res && typeof res === "object") {
        applyLightroomStatus(res);
      }
      if (typeof onCatalogPreviewRefresh === "function") {
        onCatalogPreviewRefresh();
      }
    } catch {
      // Keep current catalog status if backend endpoint unavailable
    }
  }

  const fetchLightroomStatus = fetchCatalogStatus;

  function applyCatalogProvider(provider, { persist = false, fetchStatus = true } = {}) {
    const norm = normalizeCatalogProvider(provider);
    const changed = state.catalogProvider !== norm;
    state.catalogProvider = norm;
    updateCatalogProviderLabels();
    if (changed) {
      hideDetectedLightroomCatalogs();
      state.catalogAudit = null;
      notifyDashboardIfActive();
    }
    if (persist) {
      try {
        localStorage.setItem("dupfinder_catalog_provider", norm);
      } catch {
        // Ignore storage errors
      }
      if (typeof saveSettingsPatch === "function") {
        saveSettingsPatch({ catalog_provider: norm });
      }
    }
    if (fetchStatus) {
      fetchLightroomStatus();
    }
  }

  async function fetchCatalogAudit({ silent = true } = {}) {
    if (!state.lightroom?.connected) {
      state.catalogAudit = null;
      notifyDashboardIfActive();
      return;
    }
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const reqId = ++catalogAuditRequestSeq;
    if (state.catalogAudit && state.catalogAudit.connected) {
      state.catalogAudit = { ...state.catalogAudit, loading: true };
      notifyDashboardIfActive();
    }
    try {
      const res = await apiFetch(`/api/catalog/audit?provider=${encodeURIComponent(provider)}`);
      if (reqId !== catalogAuditRequestSeq) return;
      if (res && typeof res === "object") {
        state.catalogAudit = {
          ...res,
          connected: res.connected !== false,
          provider: res.provider || provider,
          loading: false,
        };
      } else {
        state.catalogAudit = null;
      }
      notifyDashboardIfActive();
      if (!silent) {
        showToast("Catalog vs. Disk audit refreshed.", "info");
      }
    } catch (err) {
      if (reqId !== catalogAuditRequestSeq) return;
      if (state.catalogAudit) {
        state.catalogAudit = { ...state.catalogAudit, loading: false };
        notifyDashboardIfActive();
      }
      if (!silent) {
        showToast(`Catalog audit failed: ${err.message}`, "error");
      }
    }
  }

  async function connectLightroomCatalogPath(catalogPath) {
    const cleaned = String(catalogPath || "").trim();
    if (!cleaned) return;
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      if (el.btnLrConnect) el.btnLrConnect.disabled = true;
      if (el.btnLrDetect) el.btnLrDetect.disabled = true;
      const res = await apiFetch("/api/catalog/connect", {
        method: "POST",
        body: { provider, catalog_path: cleaned },
      });
      hideDetectedLightroomCatalogs();
      applyLightroomStatus(
        res && typeof res === "object"
          ? { connected: true, catalog_path: cleaned, ...res }
          : { connected: true, catalog_path: cleaned }
      );
      if (typeof onCatalogPreviewRefresh === "function") {
        onCatalogPreviewRefresh();
      }
      showToast(
        `Connected ${meta.label} catalog (${state.lightroom.photoCount.toLocaleString()} photos).`,
        "success"
      );
      if (Array.isArray(state.sets) && state.sets.length > 0 && typeof fetchResults === "function") {
        await fetchResults(true);
      }
      if (state.activeTab === "dashboard") {
        fetchCatalogAudit({ silent: true });
      }
    } catch (err) {
      showToast(`Failed to connect ${meta.label} catalog: ${err.message}`, "error");
    } finally {
      if (el.btnLrConnect) el.btnLrConnect.disabled = false;
      if (el.btnLrDetect) el.btnLrDetect.disabled = false;
    }
  }

  async function connectLightroomCatalog() {
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      if (el.btnLrConnect) el.btnLrConnect.disabled = true;
      const dlg = await apiFetch("/api/dialog/catalog", {
        method: "POST",
        body: { provider },
      });
      const catalogPath = typeof dlg?.path === "string"
        ? dlg.path.trim()
        : (typeof dlg?.catalog_path === "string" ? dlg.catalog_path.trim() : "");
      if (!catalogPath) return;
      await connectLightroomCatalogPath(catalogPath);
    } catch (err) {
      showToast(`Failed to connect ${meta.label} catalog: ${err.message}`, "error");
    } finally {
      if (el.btnLrConnect) el.btnLrConnect.disabled = false;
    }
  }

  async function autoDetectLightroomCatalogs() {
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      if (el.btnLrDetect) el.btnLrDetect.disabled = true;
      const res = await apiFetch(`/api/catalog/detect?provider=${encodeURIComponent(provider)}`);
      const rawList = Array.isArray(res?.catalogs) ? res.catalogs : (Array.isArray(res) ? res : []);
      const catalogs = rawList
        .map((item) => {
          if (typeof item === "string") {
            const p = item.trim();
            return p ? { path: p, name: getFileBasename(p) } : null;
          }
          if (item && typeof item === "object" && typeof item.path === "string" && item.path.trim()) {
            const p = item.path.trim();
            return { path: p, name: item.name || getFileBasename(p) };
          }
          return null;
        })
        .filter(Boolean);

      if (catalogs.length === 0) {
        hideDetectedLightroomCatalogs();
        showToast(`No ${meta.label} (${meta.fileLabel}) catalogs found automatically.`, "info");
        return;
      }
      if (catalogs.length === 1) {
        await connectLightroomCatalogPath(catalogs[0].path);
        return;
      }
      if (el.lrDetectedList) {
        el.lrDetectedList.innerHTML = catalogs
          .map(
            (cat) => `
            <button type="button" class="lr-detected-item" data-lr-path="${escapeHtml(cat.path)}" title="${escapeHtml(cat.path)}">
              <span class="lr-detected-name">${escapeHtml(cat.name)}</span>
              <span class="lr-detected-path">${escapeHtml(cat.path)}</span>
            </button>
          `
          )
          .join("");
        el.lrDetectedList.classList.remove("hidden");
        showToast(`Found ${catalogs.length} ${meta.label} catalogs — select one to connect.`, "info");
      }
    } catch (err) {
      showToast(`Auto-detect failed: ${err.message}`, "error");
    } finally {
      if (el.btnLrDetect) el.btnLrDetect.disabled = false;
    }
  }

  async function disconnectLightroomCatalog() {
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      if (el.btnLrDisconnect) el.btnLrDisconnect.disabled = true;
      await apiFetch(`/api/catalog/connect?provider=${encodeURIComponent(provider)}`, {
        method: "DELETE",
      });
      hideDetectedLightroomCatalogs();
      state.catalogAudit = null;
      applyLightroomStatus({
        connected: false,
        catalog_path: "",
        photo_count: 0,
        rated_count: 0,
        pending_rejects: state.lightroom?.pendingRejects || 0,
      });
      if (typeof onCatalogPreviewRefresh === "function") {
        onCatalogPreviewRefresh();
      }
      notifyDashboardIfActive();
      showToast(`Disconnected ${meta.label} catalog.`, "info");
      if (Array.isArray(state.sets) && state.sets.length > 0 && typeof fetchResults === "function") {
        await fetchResults(true);
      }
    } catch (err) {
      showToast(`Failed to disconnect ${meta.label} catalog: ${err.message}`, "error");
    } finally {
      if (el.btnLrDisconnect) el.btnLrDisconnect.disabled = false;
    }
  }

  async function openLightroomPluginFolder() {
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      await apiFetch("/api/catalog/open-plugin-folder", {
        method: "POST",
        body: { provider },
      });
      showToast(`Opened ${meta.label} ${provider === "darktable" ? "Lua script" : "plugin"} folder.`, "info");
    } catch (err) {
      showToast(`Could not open ${meta.label} folder: ${err.message}`, "error");
    }
  }

  async function refreshConnectedCatalog() {
    if (!state.lightroom?.connected) return;
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    try {
      if (el.btnCatalogRefresh) el.btnCatalogRefresh.disabled = true;
      const res = await apiFetch("/api/catalog/refresh", {
        method: "POST",
        body: { provider },
      });
      if (res && typeof res === "object") {
        applyLightroomStatus(res);
      }
      if (typeof onCatalogPreviewRefresh === "function") {
        onCatalogPreviewRefresh();
      }
      if (Array.isArray(state.sets) && state.sets.length > 0 && typeof fetchResults === "function") {
        await fetchResults(true);
      }
      if (state.activeTab === "dashboard") {
        fetchCatalogAudit({ silent: true });
      }
      showToast(
        `Reloaded ${meta.label} catalog (${state.lightroom.photoCount.toLocaleString()} photos, ${state.lightroom.ratedCount.toLocaleString()} rated).`,
        "success"
      );
    } catch (err) {
      showToast(`Failed to reload ${meta.label} catalog: ${err.message}`, "error");
    } finally {
      if (el.btnCatalogRefresh) {
        el.btnCatalogRefresh.disabled = !state.lightroom?.connected;
      }
    }
  }

  async function installDarktableLuaBridge() {
    try {
      if (el.btnInstallDtBridge) el.btnInstallDtBridge.disabled = true;
      const res = await apiFetch("/api/catalog/install-lua-bridge", {
        method: "POST",
      });
      if (res?.already_installed) {
        showToast(
          "darktable Lua bridge is already registered in luarc. Restart darktable if it is currently open.",
          "info",
          { durationMs: 5500 }
        );
      } else if (res?.backup_path) {
        showToast(
          "Installed darktable Lua bridge (luarc updated & backup created). Restart darktable to activate.",
          "success",
          { durationMs: 5500 }
        );
      } else {
        showToast(
          "Installed darktable Lua bridge (luarc updated). Restart darktable to activate.",
          "success",
          { durationMs: 5500 }
        );
      }
    } catch (err) {
      showToast(`Failed to install darktable Lua bridge: ${err.message}`, "error");
    } finally {
      if (el.btnInstallDtBridge) el.btnInstallDtBridge.disabled = false;
    }
  }

  function collectCatalogExportPayloadData() {
    const lib = resolveLibraryView();
    if (state.workspace === "library" && lib) {
      const selected = [...(lib.selectedPaths || [])];
      const winners = [...(lib.winnerPaths || [])];
      const losers = [...(lib.loserPaths || [])];
      const visible = (Array.isArray(lib.items) ? lib.items : []).map((it) => it.path).filter(Boolean);
      const rejectPaths = selected.length > 0 ? selected : losers;
      const pickPaths = winners.length > 0 ? winners : selected.length > 0 ? selected : visible;
      const tagPaths = selected.length > 0 ? selected : winners.length > 0 ? winners : visible;
      return { rejectPaths, pickPaths, groups: [], tagPaths };
    }

    const rejectPaths = [...(state.selectedPaths || [])];
    const pickSet = new Set(state.surveyWinners || []);
    const groups = [];
    const allResultPathsSet = new Set();

    const setsSource = state.mode !== "empty" ? state.sets : [];
    void getVisibleSets;
    void fetchVaultCount;

    if (state.mode !== "empty" && Array.isArray(setsSource)) {
      setsSource.forEach((dupSet, idx) => {
        const metas = Array.isArray(dupSet?.metas) ? dupSet.metas : [];
        if (!metas.length) return;
        const isHighlightsSet = state.mode === "highlights" || Boolean(dupSet?.is_highlights);
        const bestMeta = resolveBestMetaForSet(dupSet);
        if (isHighlightsSet) {
          for (const m of metas) {
            if (m?.path) pickSet.add(m.path);
          }
        } else if (bestMeta?.path) {
          pickSet.add(bestMeta.path);
        }
        const setPaths = [];
        for (const m of metas) {
          if (m?.path) {
            allResultPathsSet.add(m.path);
            setPaths.push(m.path);
          }
        }
        if (setPaths.length >= 2) {
          const bestPath = bestMeta?.path || setPaths[0];
          const orderedPaths = [bestPath, ...setPaths.filter((p) => p !== bestPath)];
          groups.push({
            name: `Set ${dupSet.id ?? idx + 1}`,
            best_path: bestPath,
            paths: orderedPaths,
          });
        }
      });
    }

    const pickPaths = [...pickSet];
    const tagPaths = rejectPaths.length > 0 ? rejectPaths : [...allResultPathsSet];
    return { rejectPaths, pickPaths, groups, tagPaths };
  }

  function updateCatalogExportConfirmState() {
    if (!el.btnCatExportConfirm) return;
    const { rejectPaths, pickPaths, groups, tagPaths } = collectCatalogExportPayloadData();
    const wantRejects = Boolean(el.chkCatExportRejects?.checked) && rejectPaths.length > 0;
    const wantPicks = Boolean(el.chkCatExportPicks?.checked) && pickPaths.length > 0;
    const wantGroups = Boolean(el.chkCatExportGroups?.checked) && groups.length > 0;
    const tagTerm = String(el.inputCatExportTag?.value || "").trim();
    const wantTags = Boolean(el.chkCatExportTags?.checked) && tagTerm.length > 0 && tagPaths.length > 0;

    if (el.inputCatExportTag) {
      el.inputCatExportTag.disabled = !el.chkCatExportTags?.checked;
    }
    el.btnCatExportConfirm.disabled = Boolean(state.actionInProgress) || !(wantRejects || wantPicks || wantGroups || wantTags);
  }

  function closeCatalogExportModal() {
    el.catalogExportModal?.classList.add("hidden");
  }

  function openCatalogExportModal() {
    if (!el.catalogExportModal || !state.lightroom?.connected || state.actionInProgress) return;
    if (typeof closeOtherOverlays === "function") closeOtherOverlays();
    if (typeof closeSettingsPopover === "function") closeSettingsPopover();

    const provider = normalizeCatalogProvider(state.catalogProvider);
    const meta = getCatalogProviderMeta(provider);
    const { rejectPaths, pickPaths, groups, tagPaths } = collectCatalogExportPayloadData();

    if (el.catalogExportModalTitle) {
      el.catalogExportModalTitle.textContent = `Export Actions to ${meta.label}`;
    }
    if (el.catExportRejectsCount) {
      el.catExportRejectsCount.textContent = `${rejectPaths.length.toLocaleString()} ${rejectPaths.length === 1 ? "file" : "files"}`;
    }
    if (el.catExportPicksCount) {
      el.catExportPicksCount.textContent = `${pickPaths.length.toLocaleString()} ${pickPaths.length === 1 ? "file" : "files"}`;
    }
    if (el.catExportGroupsCount) {
      el.catExportGroupsCount.textContent = `${groups.length.toLocaleString()} ${groups.length === 1 ? "set" : "sets"}`;
    }
    if (el.catExportGroupsSubtitle) {
      el.catExportGroupsSubtitle.textContent =
        provider === "darktable"
          ? "Native Image Groups with BEST on top"
          : "Collection Set “GlassBox Photo — Review Sets”";
    }
    if (el.catExportTagsCount) {
      el.catExportTagsCount.textContent = `${tagPaths.length.toLocaleString()} ${tagPaths.length === 1 ? "file" : "files"}`;
    }
    if (el.catExportTagHint) {
      el.catExportTagHint.innerHTML =
        provider === "darktable"
          ? "Format: <code>dupfinder|&lt;term&gt;</code>"
          : "Format: <code>GlassBox Photo &gt; &lt;term&gt;</code>";
    }

    if (el.chkCatExportRejects) {
      el.chkCatExportRejects.checked = rejectPaths.length > 0;
      el.chkCatExportRejects.disabled = rejectPaths.length === 0;
    }
    if (el.chkCatExportPicks) {
      const inLib = state.workspace === "library";
      el.chkCatExportPicks.checked = inLib
        ? rejectPaths.length === 0 && pickPaths.length > 0
        : state.mode !== "empty" && Array.isArray(state.sets) && state.sets.length > 0 && pickPaths.length > 0;
      el.chkCatExportPicks.disabled = pickPaths.length === 0;
    }
    if (el.chkCatExportGroups) {
      el.chkCatExportGroups.checked = false;
      el.chkCatExportGroups.disabled = groups.length === 0;
    }
    const lib = resolveLibraryView();
    const initialTag = state.workspace === "library"
      ? String(lib?.filters?.q || lib?.filters?.person || lib?.filters?.place || "").trim()
      : String(state.keywordSearchInfo?.query || state.keywordQuery || "").trim();
    if (el.chkCatExportTags) {
      el.chkCatExportTags.checked =
        (state.mode === "keywords" || (state.workspace === "library" && Boolean(initialTag))) && tagPaths.length > 0;
      el.chkCatExportTags.disabled = tagPaths.length === 0;
    }
    if (el.inputCatExportTag) {
      el.inputCatExportTag.value = initialTag;
    }

    updateCatalogExportConfirmState();
    el.catalogExportModal.classList.remove("hidden");
    if (el.chkCatExportTags?.checked && el.inputCatExportTag && !initialTag) {
      el.inputCatExportTag.focus();
    } else {
      el.btnCatExportConfirm?.focus();
    }
  }

  async function confirmCatalogExportModal() {
    if (state.actionInProgress) return;
    const provider = normalizeCatalogProvider(state.catalogProvider);
    const { rejectPaths, pickPaths, groups, tagPaths } = collectCatalogExportPayloadData();

    const includeRejects = Boolean(el.chkCatExportRejects?.checked) && rejectPaths.length > 0;
    const includePicks = Boolean(el.chkCatExportPicks?.checked) && pickPaths.length > 0;
    const includeGroups = Boolean(el.chkCatExportGroups?.checked) && groups.length > 0;
    const tagTerm = String(el.inputCatExportTag?.value || "").trim();
    const includeTags = Boolean(el.chkCatExportTags?.checked) && tagTerm.length > 0 && tagPaths.length > 0;

    if (!includeRejects && !includePicks && !includeGroups && !includeTags) return;

    const payload = {
      provider,
      include_rejects: includeRejects,
      include_picks: includePicks,
      include_groups: includeGroups,
      include_tags: includeTags,
      reject_paths: includeRejects ? rejectPaths : [],
      pick_paths: includePicks ? pickPaths : [],
      groups: includeGroups ? groups : [],
      tag: includeTags ? tagTerm : "",
      tag_paths: includeTags ? tagPaths : [],
    };

    const providerToastLabel = provider === "darktable" ? "darktable" : "Lightroom";

    try {
      if (typeof setActionBusy === "function") setActionBusy(true);
      if (el.btnCatExportConfirm) el.btnCatExportConfirm.disabled = true;
      const res = await apiFetch("/api/catalog/export-actions", {
        method: "POST",
        body: payload,
      });
      closeCatalogExportModal();
      await fetchCatalogStatus();

      const picksCount = Number(
        res?.picks ?? res?.picks_count ?? res?.exported_picks ?? (includePicks ? pickPaths.length : 0)
      ) || 0;
      const rejectsCount = Number(
        res?.rejects ?? res?.rejects_count ?? res?.exported_rejects ?? (includeRejects ? rejectPaths.length : 0)
      ) || 0;
      const groupsCount = Number(
        res?.groups ?? res?.groups_count ?? res?.exported_groups ?? (includeGroups ? groups.length : 0)
      ) || 0;
      const tagsCount = Number(
        res?.tags ?? res?.tags_count ?? res?.exported_tags ?? (includeTags ? tagPaths.length : 0)
      ) || 0;

      showToast(
        `Exported ${picksCount} picks, ${rejectsCount} rejects, ${groupsCount} groups, ${tagsCount} tags for ${providerToastLabel}`,
        "success",
        { durationMs: 5500 }
      );
    } catch (err) {
      showToast(`${providerToastLabel} catalog export failed: ${err.message}`, "error");
    } finally {
      if (typeof setActionBusy === "function") setActionBusy(false);
      updateCatalogExportConfirmState();
    }
  }

  async function sendSelectedToLightroom() {
    openCatalogExportModal();
  }

  function renderLightroomPillsHtml(meta, isGrid = false) {
    return renderCatalogPillsHtml(meta, isGrid);
  }

  function bindEvents() {
    if (_eventsBound) return;
    _eventsBound = true;

    el.catalogProviderControl?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-catalog-provider]");
      if (!btn) return;
      const nextProvider = btn.dataset.catalogProvider;
      if (!nextProvider) return;
      applyCatalogProvider(nextProvider, { persist: true, fetchStatus: true });
    });

    el.btnLrDetect?.addEventListener("click", autoDetectLightroomCatalogs);
    el.btnLrConnect?.addEventListener("click", connectLightroomCatalog);
    el.btnCatalogRefresh?.addEventListener("click", refreshConnectedCatalog);
    el.btnLrDisconnect?.addEventListener("click", disconnectLightroomCatalog);
    el.btnLrPluginFolder?.addEventListener("click", openLightroomPluginFolder);
    el.btnInstallDtBridge?.addEventListener("click", installDarktableLuaBridge);

    el.lrDetectedList?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-lr-path]");
      if (btn?.dataset.lrPath) {
        connectLightroomCatalogPath(btn.dataset.lrPath);
      }
    });

    el.btnSendLightroom?.addEventListener("click", openCatalogExportModal);
    el.btnCatExportClose?.addEventListener("click", closeCatalogExportModal);
    el.btnCatExportCancel?.addEventListener("click", closeCatalogExportModal);
    el.btnCatExportConfirm?.addEventListener("click", confirmCatalogExportModal);
    el.catalogExportModal?.addEventListener("click", (e) => {
      if (e.target === el.catalogExportModal) closeCatalogExportModal();
    });

    [
      el.chkCatExportRejects,
      el.chkCatExportPicks,
      el.chkCatExportGroups,
      el.chkCatExportTags,
    ].forEach((chk) => {
      chk?.addEventListener("change", updateCatalogExportConfirmState);
    });

    el.inputCatExportTag?.addEventListener("input", updateCatalogExportConfirmState);
    el.inputCatExportTag?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        if (!el.btnCatExportConfirm?.disabled) {
          confirmCatalogExportModal();
        }
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeCatalogExportModal();
      }
    });
  }

  return {
    normalizeCatalogProvider,
    getCatalogProviderMeta,
    updateCatalogProviderLabels,
    applyCatalogProvider,
    applyLightroomStatus,
    updateLightroomUI,
    fetchCatalogStatus,
    fetchLightroomStatus,
    fetchCatalogAudit,
    hideDetectedLightroomCatalogs,
    autoDetectLightroomCatalogs,
    connectLightroomCatalogPath,
    connectLightroomCatalog,
    refreshConnectedCatalog,
    disconnectLightroomCatalog,
    openLightroomPluginFolder,
    installDarktableLuaBridge,
    collectCatalogExportPayloadData,
    updateCatalogExportConfirmState,
    openCatalogExportModal,
    closeCatalogExportModal,
    confirmCatalogExportModal,
    sendSelectedToLightroom,
    renderLightroomPillsHtml,
    bindEvents,
  };
}
