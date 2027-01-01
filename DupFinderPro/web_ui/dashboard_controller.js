/**
 * DupFinder Pro — Dashboard, Integrity Scrub, 3-2-1 Backup Auditor & Gear Analytics Controller
 *
 * Encapsulates dashboard overview rendering, Archive Integrity & Bit-Rot scrubbing,
 * 3-2-1 Backup Auditor & sync polling, Library Dashboard telemetry, and Gear & Optical Lab
 * analytics, wrapped in defensive error boundaries so widget failures degrade gracefully.
 *
 * Strict CSP compliant: zero inline event handlers, zero window.alert/confirm/prompt.
 */
import { renderDashboard, renderGearAnalytics } from "./dashboard.js";
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  formatBytes as defaultFormatBytes,
  getFileBasename as defaultGetFileBasename,
  showToast as defaultShowToast,
} from "./utils.js";

/**
 * Create the Dashboard & Analytics controller.
 *
 * @param {object} deps
 * @param {object} deps.el - Shared DOM element map from app.js
 * @param {object} deps.state - Shared application state from app.js
 * @param {Function} [deps.apiFetch] - JSON API fetch helper
 * @param {Function} [deps.showToast] - Toast notification helper
 * @param {Function} [deps.formatBytes] - Byte formatting helper
 * @param {Function} [deps.escapeHtml] - HTML escaping helper
 * @param {Function} [deps.getFileBasename] - Basename extraction helper
 * @param {Function} deps.showConfirmModal - Async confirmation modal
 * @param {Function} [deps.updateUndoRedoUI] - Syncs undo/redo button state
 * @param {Function} [deps.openPath] - Opens file or containing folder natively
 * @param {Function} deps.switchTab - Switches active main tab
 * @param {Function} deps.switchWorkspace - Switches active workspace ("session" | "library")
 * @param {Function|null} [deps.getLibraryView] - Lazy getter for LibraryView (avoids TDZ)
 * @param {object|null} [deps.libraryView] - Optional LibraryView fallback
 * @param {Function|null} [deps.applyFilterChip] - Optional callback to apply a dashboard filter query
 * @param {Function|null} [deps.fetchResults] - Refreshes session scan results
 * @param {Function|null} [deps.renderResults] - Re-renders current session results
 * @param {Function|null} [deps.updateSelectionUI] - Syncs selection toolbar state
 * @param {Function|null} [deps.selectClonedFolderRedundant] - Selects redundant files from a cloned folder
 * @param {Function|null} [deps.fetchCatalogAudit] - Refreshes Catalog vs. Disk audit
 */
export function createDashboardController({
  el,
  state,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  formatBytes = defaultFormatBytes,
  escapeHtml = defaultEscapeHtml,
  getFileBasename = defaultGetFileBasename,
  showConfirmModal,
  updateUndoRedoUI = null,
  openPath = null,
  switchTab,
  switchWorkspace,
  getLibraryView = null,
  libraryView = null,
  applyFilterChip = null,
  fetchResults = null,
  renderResults = null,
  updateSelectionUI = null,
  selectClonedFolderRedundant = null,
  fetchCatalogAudit = null,
}) {
  let _integrityPollTimer = null;
  let _backupSyncPollTimer = null;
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

  function stopPolling() {
    if (_integrityPollTimer) {
      clearInterval(_integrityPollTimer);
      _integrityPollTimer = null;
    }
    if (_backupSyncPollTimer) {
      clearInterval(_backupSyncPollTimer);
      _backupSyncPollTimer = null;
    }
  }

  async function fetchDashboardStats() {
    try {
      const data = await apiFetch("/api/dashboard");
      if (data && typeof data === "object") {
        const stats = data.dashboard_stats && typeof data.dashboard_stats === "object"
          ? data.dashboard_stats
          : data;
        state.dashboardStats = {
          ...(state.dashboardStats || {}),
          ...stats,
          health_issues: Array.isArray(stats.health_issues)
            ? stats.health_issues
            : Array.isArray(state.dashboardStats?.health_issues)
              ? state.dashboardStats.health_issues
              : [],
        };
        if (state.activeTab === "dashboard") {
          refreshDashboardView();
        }
      }
    } catch {
      // Non-blocking fallback to dashboard_stats from /api/results
    }
  }

  async function fetchIntegrityStatus({ silent = true } = {}) {
    try {
      const res = await apiFetch("/api/integrity/status");
      const wasRunning = Boolean(state.integrityStatus?.running);
      state.integrityStatus = res;
      if (res?.running) {
        if (!_integrityPollTimer) {
          _integrityPollTimer = setInterval(() => fetchIntegrityStatus({ silent: true }), 1200);
        }
      } else if (_integrityPollTimer) {
        clearInterval(_integrityPollTimer);
        _integrityPollTimer = null;
        if (wasRunning) {
          const br = Number(res?.suspected_bitrot || 0);
          const bad = Number(res?.unreadable || 0) + Number(res?.zero_byte || 0);
          showToast(
            br > 0 || bad > 0
              ? `Integrity Scrub complete: ${br} suspected bit-rot, ${bad} unreadable/0-byte file(s)!`
              : `Integrity Scrub complete: ${Number(res?.ok || 0).toLocaleString()} file(s) verified OK.`,
            br > 0 || bad > 0 ? "warning" : "success"
          );
        }
      }
      if (state.activeTab === "dashboard") {
        refreshDashboardView();
      }
    } catch (err) {
      if (_integrityPollTimer) {
        clearInterval(_integrityPollTimer);
        _integrityPollTimer = null;
      }
      if (!silent) showToast(`Could not fetch integrity status: ${err.message}`, "error");
    }
  }

  async function startIntegrityScrub({ onlyUnscrubbed = false } = {}) {
    try {
      await apiFetch("/api/integrity/scrub", {
        method: "POST",
        body: { only_unscrubbed: Boolean(onlyUnscrubbed) },
      });
      showToast("Started Archive Integrity & Bit-Rot scrub…", "info");
      await fetchIntegrityStatus({ silent: true });
    } catch (err) {
      showToast(`Failed to start integrity scrub: ${err.message}`, "error");
    }
  }

  async function cancelIntegrityScrub() {
    try {
      await apiFetch("/api/integrity/cancel", { method: "POST" });
      showToast("Cancelling integrity scrub…", "info");
    } catch (err) {
      showToast(`Cancel failed: ${err.message}`, "error");
    }
  }

  async function repairIntegrityIssue(item) {
    const corruptPath = String(item?.path || "").trim();
    if (!corruptPath) return;

    let dlg;
    try {
      dlg = await apiFetch("/api/dialog/image", { method: "POST" });
    } catch (err) {
      showToast(`Backup file picker failed: ${err.message}`, "error");
      return;
    }
    const healthyBackupPath = String(dlg?.path || "").trim();
    if (!healthyBackupPath) return;

    let dryRes;
    try {
      dryRes = await apiFetch("/api/integrity/repair", {
        method: "POST",
        body: {
          corrupt_path: corruptPath,
          healthy_backup_path: healthyBackupPath,
          dry_run: true,
        },
      });
    } catch (err) {
      showToast(`Bit-rot repair verification failed: ${err.message}`, "error");
      return;
    }

    if (dryRes?.already_healthy) {
      showToast(
        `File already matches backup SHA-256 (${String(dryRes.verified_sha256 || "").slice(0, 12)}…) — no repair needed.`,
        "info"
      );
      return;
    }

    const verifiedSha = String(dryRes?.verified_sha256 || "");
    const corruptSha = String(dryRes?.corrupt_sha256 || "");
    const quarantinePlan = String(dryRes?.planned_quarantine_path || "");
    const confirmed = typeof showConfirmModal === "function"
      ? await showConfirmModal(
          "Confirm Guided Bit-Rot Repair",
          `Replace damaged file:\n${corruptPath}\n\nWith verified healthy backup (read-only source):\n${healthyBackupPath}\n\n• Verified Backup SHA-256: ${verifiedSha}\n• Current Damaged SHA-256: ${corruptSha}\n• Quarantine Plan (damaged copy preserved first):\n${quarantinePlan}`,
          "Repair & Verify"
        )
      : false;
    if (!confirmed) return;

    try {
      const res = await apiFetch("/api/integrity/repair", {
        method: "POST",
        body: {
          corrupt_path: corruptPath,
          healthy_backup_path: healthyBackupPath,
          expected_sha256: verifiedSha || undefined,
          dry_run: false,
        },
      });
      const qPath = String(res?.quarantine_path || quarantinePlan || "").trim();
      showToast(
        qPath
          ? `Bit-rot repaired & SHA-256 verified (${getFileBasename(corruptPath)}). Damaged copy quarantined at ${qPath}`
          : `Bit-rot repaired & SHA-256 verified (${getFileBasename(corruptPath)}).`,
        "success"
      );
      await fetchIntegrityStatus({ silent: true });
    } catch (err) {
      showToast(`Bit-rot repair failed: ${err.message}`, "error");
    }
  }

  async function exportIntegrityReport(fmt = "json") {
    const mode = String(fmt || "json").toLowerCase();
    if (mode === "html") {
      try {
        const res = await apiFetch("/api/backup/health-report", {
          method: "POST",
          body: { scope: state.backupAuditScope || "important" },
        });
        const savedPath = String(res?.path || "").trim();
        showToast(
          savedPath
            ? `Archive Health Report (.html) saved to ${savedPath}`
            : "Exported Archive Health Report (.html).",
          "success"
        );
        if (savedPath && typeof openPath === "function") {
          openPath(savedPath, "file");
        }
      } catch (err) {
        showToast(`Health Report export failed: ${err.message}`, "error");
      }
      return;
    }
    const ext = mode === "csv" ? "csv" : "json";
    try {
      const res = await apiFetch("/api/integrity/export", {
        method: "POST",
        body: { format: ext },
      });
      const savedPath = res?.path || "";
      showToast(
        savedPath
          ? `Integrity report (${ext.toUpperCase()}) saved to ${savedPath}`
          : `Exported integrity report (${ext.toUpperCase()}).`,
        "success"
      );
    } catch (err) {
      showToast(`Integrity report export failed: ${err.message}`, "error");
    }
  }

  async function fetchBackupAudit({ scope = state.backupAuditScope, silent = true } = {}) {
    const normalizedScope = ["important", "winners", "all"].includes(String(scope || "").toLowerCase())
      ? String(scope).toLowerCase()
      : "important";
    state.backupAuditScope = normalizedScope;
    try {
      const res = await apiFetch(
        `/api/backup/audit?scope=${encodeURIComponent(normalizedScope)}&limit=100`
      );
      state.backupAudit = res;
      if (state.activeTab === "dashboard") {
        refreshDashboardView();
      }
    } catch (err) {
      if (!silent) showToast(`Could not run 3-2-1 backup audit: ${err.message}`, "error");
    }
  }

  async function fetchBackupSyncStatus({ silent = true } = {}) {
    try {
      const res = await apiFetch("/api/backup/sync/status");
      const wasRunning = Boolean(state.backupSyncStatus?.running);
      state.backupSyncStatus = res;
      if (res?.running) {
        if (!_backupSyncPollTimer) {
          _backupSyncPollTimer = setInterval(() => fetchBackupSyncStatus({ silent: true }), 1000);
        }
      } else if (_backupSyncPollTimer) {
        clearInterval(_backupSyncPollTimer);
        _backupSyncPollTimer = null;
        if (wasRunning) {
          if (typeof updateUndoRedoUI === "function") {
            updateUndoRedoUI(res);
          }
          const copied = Number(res?.copied_count ?? res?.copied ?? 0);
          const sidecars = Number(res?.sidecars_copied_count ?? 0);
          const skipped = Number(res?.skipped_offline ?? res?.skipped ?? 0);
          const errMsg = res?.error
            ? String(res.error)
            : (Array.isArray(res?.errors) && res.errors[0] ? String(res.errors[0]) : "");
          const sidecarSuffix = sidecars > 0 ? ` (+ ${sidecars.toLocaleString()} sidecar${sidecars === 1 ? "" : "s"})` : "";
          if (res?.cancelled) {
            showToast(
              `Backup sync cancelled (${copied.toLocaleString()} file${copied === 1 ? "" : "s"} copied).`,
              "info"
            );
          } else if (errMsg && copied === 0) {
            showToast(errMsg, "error");
          } else if (errMsg || skipped > 0) {
            showToast(
              `Backup sync finished: ${copied.toLocaleString()} copied${sidecarSuffix}, ${skipped.toLocaleString()} skipped offline.`,
              "warning"
            );
          } else {
            showToast(
              `Backup sync complete: ${copied.toLocaleString()} file${copied === 1 ? "" : "s"}${sidecarSuffix} mirrored to backup drive.`,
              "success"
            );
          }
          await fetchBackupAudit({ scope: state.backupAuditScope, silent: true });
        }
      }
      if (state.activeTab === "dashboard") {
        refreshDashboardView();
      }
    } catch (err) {
      if (_backupSyncPollTimer) {
        clearInterval(_backupSyncPollTimer);
        _backupSyncPollTimer = null;
      }
      if (!silent) showToast(`Could not check backup sync status: ${err.message}`, "error");
    }
  }

  async function startBackupSyncToTarget() {
    const summary =
      state.backupAudit?.summary && typeof state.backupAudit.summary === "object"
        ? state.backupAudit.summary
        : state.backupAudit || {};
    const spofCount = Number(summary.spof_count ?? summary.single_drive_risk_count ?? 0);
    const spofBytes = Number(summary.spof_bytes ?? summary.single_drive_risk_bytes ?? 0);
    if (spofCount <= 0) {
      showToast("No single-drive risk (SPOF) files to sync in the current scope.", "info");
      return;
    }

    let dlg;
    try {
      dlg = await apiFetch("/api/dialog/folder", { method: "POST" });
    } catch (err) {
      showToast(`Folder dialog failed: ${err.message}`, "error");
      return;
    }
    if (!dlg?.path) return;

    const targetDir = dlg.path;
    const confirmed = typeof showConfirmModal === "function"
      ? await showConfirmModal(
          "Sync Missing Photos to Backup Drive",
          `Copy ${spofCount.toLocaleString()} at-risk photo${spofCount === 1 ? "" : "s"} (${formatBytes(spofBytes)}) to:\n${targetDir}\n\n• Source files remain 100% read-only (copy-only).\n• Full Ctrl+Z Undo support is enabled.\n• The destination folder will be registered as a Library backup root so future audits track redundancy automatically.`,
          "Start Backup Sync"
        )
      : false;
    if (!confirmed) return;

    try {
      await apiFetch("/api/backup/sync-to-target", {
        method: "POST",
        body: {
          scope: state.backupAuditScope || "important",
          target_dir: targetDir,
          organize_by_date: true,
          sync_sidecars: true,
          register_target_root: true,
        },
      });
      showToast("Started 3-2-1 backup sync to target drive…", "info");
      await fetchBackupSyncStatus({ silent: true });
    } catch (err) {
      showToast(`Failed to start backup sync: ${err.message}`, "error");
    }
  }

  async function cancelBackupSync() {
    try {
      await apiFetch("/api/backup/sync/cancel", { method: "POST" });
      showToast("Cancelling backup sync…", "info");
    } catch (err) {
      showToast(`Cancel backup sync failed: ${err.message}`, "error");
    }
  }

  async function exportBackupAuditReport(fmt = "json") {
    const ext = String(fmt).toLowerCase() === "csv" ? "csv" : "json";
    try {
      const res = await apiFetch("/api/backup/export", {
        method: "POST",
        body: { format: ext, scope: state.backupAuditScope || "important" },
      });
      const savedPath = res?.path || "";
      showToast(
        savedPath
          ? `3-2-1 Backup audit report (${ext.toUpperCase()}) saved to ${savedPath}`
          : `Exported 3-2-1 backup audit report (${ext.toUpperCase()}).`,
        "success"
      );
    } catch (err) {
      showToast(`Backup audit export failed: ${err.message}`, "error");
    }
  }

  async function fetchLibraryDashboard({ silent = true } = {}) {
    try {
      const data = await apiFetch("/api/library/dashboard?include_offline=false");
      state.libraryDashboard = data;
      refreshDashboardView();
    } catch (err) {
      if (!silent) showToast(`Library dashboard failed: ${err.message}`, "error");
    }
  }

  function refreshDashboardView() {
    const applyDashboardFilter = (filterValue) => {
      const q = String(filterValue || "").trim();
      if (!q) return;
      if (typeof applyFilterChip === "function") {
        applyFilterChip(q);
        return;
      }
      if (typeof switchWorkspace === "function") switchWorkspace("session");
      state.query = q;
      if (el.inputSearch) el.inputSearch.value = q;
      el.btnClearSearch?.classList.remove("hidden");
      if (typeof switchTab === "function") switchTab("results");
      if (typeof fetchResults === "function") fetchResults(true);
      showToast(`Filtered by ${q}`, "info");
    };

    if (el.dashboardContent) {
      try {
        renderDashboard(
          el.dashboardContent,
          state.dashboardStats,
          {
            totalSets: state.totalSets,
            totalWastedSpace: state.totalWastedSpace,
            selectedCount: state.selectedPaths?.size || 0,
          },
          applyDashboardFilter,
          applyDashboardFilter,
          selectClonedFolderRedundant,
          (path) => {
            if (typeof openPath === "function") openPath(path, "folder");
          },
          state.catalogAudit,
          () => {
            if (typeof fetchCatalogAudit === "function") {
              fetchCatalogAudit({ silent: false });
            }
          },
          {
            state: state.integrityStatus || null,
            onRunScrub: (opts) => startIntegrityScrub(opts),
            onCancelScrub: () => cancelIntegrityScrub(),
            onExportReport: (fmt) => exportIntegrityReport(fmt),
            onRepairIssue: (item) => repairIntegrityIssue(item),
          },
          {
            source: state.dashboardOverviewSource || "session",
            libraryData: state.libraryDashboard,
            onSourceChange: (nextSource) => {
              state.dashboardOverviewSource = nextSource;
              if (nextSource === "library") {
                fetchLibraryDashboard({ silent: false });
              } else {
                refreshDashboardView();
              }
            },
            onLibraryFolderClick: (rootId, folderPath) => {
              if (typeof switchWorkspace === "function") switchWorkspace("library");
              if (typeof switchTab === "function") switchTab("results");
              const lib = resolveLibraryView();
              if (rootId !== null && rootId !== undefined && lib?.filterByRootId) {
                lib.filterByRootId(rootId);
                showToast(`Filtered Library to folder: ${getFileBasename(folderPath)}`, "info");
              }
            },
            onLibraryTypeClick: (ext) => {
              if (typeof switchWorkspace === "function") switchWorkspace("library");
              if (typeof switchTab === "function") switchTab("results");
              const lib = resolveLibraryView();
              if (lib?.filterByExtOrMediaType) {
                lib.filterByExtOrMediaType(ext);
              }
              showToast(`Filtered Library by ${ext}`, "info");
            },
          },
          {
            state: state.backupAudit || null,
            scope: state.backupAuditScope || "important",
            syncStatus: state.backupSyncStatus || null,
            onScopeChange: (nextScope) => {
              state.backupAuditScope = nextScope;
              fetchBackupAudit({ scope: nextScope, silent: false });
            },
            onScrubUnhashed: () => startIntegrityScrub({ onlyUnscrubbed: true }),
            onSyncMissing: () => startBackupSyncToTarget(),
            onCancelSync: () => cancelBackupSync(),
            onRefresh: () => fetchBackupAudit({ scope: state.backupAuditScope, silent: false }),
            onExport: (fmt) => exportBackupAuditReport(fmt),
            onExportHealthReport: () => exportIntegrityReport("html"),
          }
        );
      } catch (err) {
        console.error("[Dashboard] renderDashboard error:", err);
        const msg = escapeHtml(err?.message || "Unexpected dashboard rendering error");
        el.dashboardContent.innerHTML = `<div class="empty-state"><h3>Dashboard Overview Unavailable</h3><p>${msg}</p></div>`;
        showToast(`Dashboard render error: ${err?.message || "Unknown error"}`, "error");
      }
    }

    if (state.dashboardSubTab === "gear") {
      fetchGearAnalytics({ silent: true });
    }
  }

  function applyGearFilter(filter) {
    if (!filter || !filter.value) return;
    const kind = filter.kind === "camera" ? "camera" : "lens";
    const value = String(filter.value).trim();
    if (!value) return;
    if (state.workspace === "library" || state.gearSource === "library") {
      if (typeof switchWorkspace === "function") switchWorkspace("library");
      if (typeof switchTab === "function") switchTab("results");
      const lib = resolveLibraryView();
      lib?.filterByGear?.({ kind, value });
      showToast(`Filtered Library by ${kind}: ${value}`, "info");
      return;
    }
    state.gearFilter = { kind, value };
    if (typeof switchTab === "function") switchTab("results");
    if (typeof renderResults === "function") renderResults();
    if (typeof updateSelectionUI === "function") updateSelectionUI();
    showToast(`Filtered results by ${kind}: ${value}`, "info");
  }

  function renderGearAnalyticsView(data) {
    if (!el.dashboardGearContent) return;
    try {
      renderGearAnalytics(
        el.dashboardGearContent,
        data,
        undefined,
        (filter) => applyGearFilter(filter),
        (person) => {
          if (state.workspace === "library" || state.gearSource === "library") {
            if (typeof switchWorkspace === "function") switchWorkspace("library");
            if (typeof switchTab === "function") switchTab("results");
            const lib = resolveLibraryView();
            lib?.filterByPersonName?.(person.name);
            showToast(`Filtered Library to "${person.name}".`, "info");
            return;
          }
          state.personFilter = { person_id: person.person_id, name: person.name };
          if (typeof switchTab === "function") switchTab("results");
          if (el.resultsList) el.resultsList.scrollTop = 0;
          if (typeof renderResults === "function") renderResults();
          showToast(`Filtered results to "${person.name}".`, "info");
        },
        {
          source: state.gearSource,
          diagnosingBlur: state.gearBlurDiagnosing,
          opticalLabV2: state.opticalLabV2 || null,
          onSourceChange: (nextSource) => {
            state.gearAnalytics = null;
            fetchGearAnalytics({ silent: false, source: nextSource });
          },
          onRefresh: () => {
            fetchGearAnalytics({ silent: false, source: state.gearSource, force: true });
          },
          onRunBlurDiagnosis: () => {
            if (!state.gearBlurDiagnosing) {
              fetchGearAnalytics({ silent: false, source: state.gearSource, diagnoseBlur: true });
            }
          },
          onSampleAfHeatmap: async () => {
            showToast("Sampling camera AF-point headers from disk (80 shots)…", "info");
            try {
              const v2 = await apiFetch("/api/library/optical-lab-v2?sample_af=true&max_af_samples=80");
              state.opticalLabV2 = v2;
              renderGearAnalyticsView(state.gearAnalytics);
              showToast(`AF Hit-Rate Heatmap updated (${v2?.af_heatmap?.matched_photos || 0} AF shots).`, "success");
            } catch (err) {
              showToast(`AF sampling failed: ${err.message}`, "error");
            }
          },
          onOpenFile: (path) => {
            if (typeof openPath === "function") openPath(path, "file");
          },
        }
      );
    } catch (err) {
      console.error("[Dashboard] renderGearAnalytics error:", err);
      const msg = escapeHtml(err?.message || "Unexpected gear analytics rendering error");
      el.dashboardGearContent.innerHTML = `<div class="empty-state"><h3>Gear Telemetry Unavailable</h3><p>${msg}</p></div>`;
      showToast(`Gear analytics render error: ${err?.message || "Unknown error"}`, "error");
    }
  }

  async function fetchGearAnalytics({ silent = true, source = null, diagnoseBlur = false, force = false } = {}) {
    if (!el.dashboardGearContent) return;
    if (source === "library" || source === "session") {
      state.gearSource = source;
    }
    const activeSource = state.gearSource || "session";
    if (diagnoseBlur) {
      state.gearBlurDiagnosing = true;
    }
    if (el.btnRefreshGearAnalytics) el.btnRefreshGearAnalytics.disabled = true;
    if (!state.gearAnalytics) {
      el.dashboardGearContent.innerHTML = `<div class="empty-state"><h3>Loading Gear &amp; Optical Lab Telemetry&hellip;</h3><p>Reading cached EXIF headers (zero pixel re-decoding).</p></div>`;
    } else if (diagnoseBlur) {
      renderGearAnalyticsView(state.gearAnalytics);
    }
    try {
      const qs = new URLSearchParams({ source: activeSource });
      if (diagnoseBlur) qs.set("diagnose_blur", "true");
      if (force) qs.set("force", "true");
      const v2Url = force
        ? "/api/library/optical-lab-v2?force=true"
        : "/api/library/optical-lab-v2";
      const [data, v2Data] = await Promise.all([
        apiFetch(`/api/analytics/gear?${qs.toString()}`),
        apiFetch(v2Url).catch(() => null),
      ]);
      state.gearAnalytics = data;
      state.opticalLabV2 = v2Data;
      state.gearBlurDiagnosing = false;
      renderGearAnalyticsView(data);
      if (diagnoseBlur) {
        const bd = data?.optical_lab?.blur_diagnosis || {};
        showToast(
          `FFT blur diagnosis complete: ${Number(bd.motion_blur_count || 0)} motion shake, ${Number(bd.defocus_count || 0)} defocus.`,
          "success"
        );
      } else if (!silent) {
        showToast("Gear & Optical Lab analytics refreshed.", "success");
      }
    } catch (err) {
      state.gearBlurDiagnosing = false;
      if (!silent) showToast(`Gear analytics failed: ${err.message}`, "error");
      el.dashboardGearContent.innerHTML = `<div class="empty-state"><h3>Gear Telemetry Unavailable</h3><p>${escapeHtml(err.message)}</p></div>`;
    } finally {
      if (el.btnRefreshGearAnalytics) el.btnRefreshGearAnalytics.disabled = false;
    }
  }

  function switchDashboardSubTab(tab) {
    const next = tab === "gear" ? "gear" : "overview";
    state.dashboardSubTab = next;
    el.btnDashTabOverview?.classList.toggle("active", next === "overview");
    el.btnDashTabOverview?.setAttribute("aria-selected", String(next === "overview"));
    el.btnDashTabGear?.classList.toggle("active", next === "gear");
    el.btnDashTabGear?.setAttribute("aria-selected", String(next === "gear"));
    el.dashboardContent?.classList.toggle("hidden", next !== "overview");
    el.dashboardGearContent?.classList.toggle("hidden", next !== "gear");
    el.btnRefreshGearAnalytics?.classList.toggle("hidden", next !== "gear");
    if (next === "gear") {
      fetchGearAnalytics({ silent: true });
    }
  }

  function bindEvents() {
    if (_eventsBound) return;
    _eventsBound = true;

    el.btnDashTabOverview?.addEventListener("click", () => switchDashboardSubTab("overview"));
    el.btnDashTabGear?.addEventListener("click", () => switchDashboardSubTab("gear"));
    el.btnRefreshGearAnalytics?.addEventListener("click", () => fetchGearAnalytics({ silent: false }));
  }

  return {
    fetchDashboardStats,
    fetchIntegrityStatus,
    startIntegrityScrub,
    cancelIntegrityScrub,
    repairIntegrityIssue,
    exportIntegrityReport,
    fetchBackupAudit,
    fetchBackupSyncStatus,
    startBackupSyncToTarget,
    cancelBackupSync,
    exportBackupAuditReport,
    fetchLibraryDashboard,
    refreshDashboardView,
    switchDashboardSubTab,
    applyGearFilter,
    renderGearAnalyticsView,
    fetchGearAnalytics,
    stopPolling,
    bindEvents,
  };
}
