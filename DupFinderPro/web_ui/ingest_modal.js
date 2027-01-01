/**
 * GlassBox Photo — Import from SD Card Modal Controller
 * Zero-build ES module, strict CSP compliant (zero inline handlers, zero native dialogs).
 */
import { apiFetch as defaultApiFetch, escapeHtml, formatBytes, getFileBasename } from "./utils.js";

const POLL_INTERVAL_MS = 350;
const MAX_SAMPLE_ITEMS = 25;

export function createCardIngestController(options = {}) {
  const apiFetch = options.apiFetch || defaultApiFetch;
  const showToast = options.showToast || (() => {});
  const onBrowseFolder = options.onBrowseFolder || null;
  const onIngestComplete = options.onIngestComplete || null;
  const onOpenImportedShoot = options.onOpenImportedShoot || null;

  const modal = document.getElementById("card-ingest-modal");
  const btnCloseX = document.getElementById("btn-ingest-close-x");
  const btnClose = document.getElementById("btn-ingest-close");
  const drivesRow = document.getElementById("ingest-drives-row");
  const driveChips = document.getElementById("ingest-drive-chips");
  const inputSource = document.getElementById("input-ingest-source");
  const btnBrowseSource = document.getElementById("btn-ingest-browse-source");
  const inputDest = document.getElementById("input-ingest-dest");
  const btnBrowseDest = document.getElementById("btn-ingest-browse-dest");
  const inputEvent = document.getElementById("input-ingest-event");
  const selectPattern = document.getElementById("select-ingest-pattern");
  const selectXmpTemplate = document.getElementById("select-ingest-xmp-template");
  const selectCullingRule = document.getElementById("select-ingest-culling-rule");
  const chkSkipDups = document.getElementById("chk-ingest-skip-dups");
  const chkVideos = document.getElementById("chk-ingest-videos");
  const chkAutoIndex = document.getElementById("chk-ingest-auto-index");
  const previewBox = document.getElementById("ingest-preview-box");
  const previewSummary = document.getElementById("ingest-preview-summary");
  const previewList = document.getElementById("ingest-preview-list");
  const progressWrap = document.getElementById("ingest-progress-wrap");
  const progressLabel = document.getElementById("ingest-progress-label");
  const progressFill = document.getElementById("ingest-progress-fill");
  const btnPreview = document.getElementById("btn-ingest-preview");
  const btnStart = document.getElementById("btn-ingest-start");
  const btnCancel = document.getElementById("btn-ingest-cancel");
  const btnOpenShoot = document.getElementById("btn-ingest-open-shoot");

  let bound = false;
  let running = false;
  let previewing = false;
  let pollTimer = null;
  let lastResult = null;
  let detectedDrives = [];
  let previousFocus = null;

  function isOpen() {
    return Boolean(modal && !modal.classList.contains("hidden"));
  }

  function cleanPath(val) {
    return String(val || "").trim().replace(/^["']+|["']+$/g, "").trim();
  }

  function getPayload() {
    const tplId = String(selectXmpTemplate?.value || "").trim();
    const out = {
      source_dir: cleanPath(inputSource?.value),
      dest_root: cleanPath(inputDest?.value),
      event_name: String(inputEvent?.value || "").trim(),
      date_pattern: String(selectPattern?.value ?? ""),
      include_videos: Boolean(chkVideos?.checked),
      skip_duplicates: Boolean(chkSkipDups?.checked),
      auto_index: Boolean(chkAutoIndex?.checked),
    };
    if (tplId) out.xmp_template_id = tplId;
    return out;
  }

  async function loadXmpTemplates() {
    if (!selectXmpTemplate) return;
    const prevVal = String(selectXmpTemplate.value || "");
    try {
      const data = await apiFetch("/api/xmp/templates");
      const list = Array.isArray(data?.templates) ? data.templates : [];
      const opts = ['<option value="">None (no metadata template)</option>'];
      for (const tpl of list) {
        const id = String(tpl?.id || "");
        const name = String(tpl?.name || id);
        if (!id) continue;
        const hint = tpl?.rights ? ` — ${tpl.rights}` : tpl?.creator ? ` — ${tpl.creator}` : "";
        opts.push(`<option value="${escapeHtml(id)}">${escapeHtml(name + hint)}</option>`);
      }
      selectXmpTemplate.innerHTML = opts.join("");
      if (prevVal && list.some((t) => String(t?.id || "") === prevVal)) {
        selectXmpTemplate.value = prevVal;
      }
    } catch {
      // Keep default None option if offline/unavailable
    }
  }

  function syncDriveChipHighlight() {
    if (!driveChips) return;
    const current = cleanPath(inputSource?.value).toLowerCase();
    driveChips.querySelectorAll("[data-ingest-drive-path]").forEach((btn) => {
      const p = String(btn.dataset.ingestDrivePath || "").toLowerCase();
      btn.classList.toggle("active", Boolean(current && p && current === p));
    });
  }

  function updateControlsState() {
    const src = cleanPath(inputSource?.value);
    const dst = cleanPath(inputDest?.value);
    const ready = Boolean(src && dst);
    const locked = running || previewing;

    if (inputSource) inputSource.disabled = running;
    if (inputDest) inputDest.disabled = running;
    if (inputEvent) inputEvent.disabled = running;
    if (selectPattern) selectPattern.disabled = running;
    if (selectXmpTemplate) selectXmpTemplate.disabled = running;
    if (chkSkipDups) chkSkipDups.disabled = running;
    if (chkVideos) chkVideos.disabled = running;
    if (chkAutoIndex) chkAutoIndex.disabled = running;
    if (btnBrowseSource) btnBrowseSource.disabled = running;
    if (btnBrowseDest) btnBrowseDest.disabled = running;
    if (btnPreview) btnPreview.disabled = !ready || locked;
    if (btnStart) btnStart.disabled = !ready || locked;
    if (btnCancel) btnCancel.classList.toggle("hidden", !running);
    if (btnClose) btnClose.disabled = running;
    if (btnCloseX) btnCloseX.disabled = running;
    syncDriveChipHighlight();
  }

  function stopPolling() {
    if (pollTimer !== null) {
      window.clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function resetPreview() {
    if (previewBox) previewBox.classList.add("hidden");
    if (previewSummary) previewSummary.innerHTML = "";
    if (previewList) previewList.innerHTML = "";
  }

  function renderDrives(drives) {
    detectedDrives = Array.isArray(drives) ? drives : [];
    if (!drivesRow || !driveChips) return;
    if (detectedDrives.length === 0) {
      drivesRow.classList.add("hidden");
      driveChips.innerHTML = "";
      return;
    }
    driveChips.innerHTML = detectedDrives
      .map((d) => {
        const dcimPath = String(d?.dcim_path || d?.drive || "").trim();
        const label = String(d?.label || d?.drive || dcimPath || "SD Card").trim();
        const driveTag = String(d?.drive || "").trim();
        const title = dcimPath || driveTag;
        return `
          <button type="button" class="ingest-drive-chip" data-ingest-drive-path="${escapeHtml(dcimPath)}" title="${escapeHtml(title)}">
            <span>${escapeHtml(label)}</span>
            ${dcimPath ? `<span class="ingest-drive-chip-path">${escapeHtml(dcimPath)}</span>` : ""}
          </button>
        `;
      })
      .join("");
    drivesRow.classList.remove("hidden");
    syncDriveChipHighlight();
  }

  async function loadDrives() {
    try {
      const data = await apiFetch("/api/ingest/drives");
      renderDrives(data?.drives || []);
    } catch {
      renderDrives([]);
    }
  }

  function renderPreview(data) {
    if (!previewBox || !previewSummary || !previewList) return;
    const totalFiles = Number(data?.total_files || 0);
    const newFiles = Number(data?.new_files || 0);
    const dupFiles = Number(data?.duplicate_files || 0);
    const rawCount = Number(data?.raw_count || 0);
    const jpegCount = Number(data?.jpeg_count || 0);
    const videoCount = Number(data?.video_count || 0);
    const newBytes = Number(data?.new_bytes || 0);
    const freeBytes = Number(data?.free_dest_bytes || 0);
    const targetFolders = Array.isArray(data?.target_folders) ? data.target_folders : [];
    const sampleItems = Array.isArray(data?.sample_items) ? data.sample_items : [];

    const breakdownParts = [];
    if (rawCount > 0) breakdownParts.push(`${rawCount} RAW`);
    if (jpegCount > 0) breakdownParts.push(`${jpegCount} JPG`);
    if (videoCount > 0) breakdownParts.push(`${videoCount} Video`);
    const breakdownText = breakdownParts.length ? breakdownParts.join(" · ") : `${totalFiles} scanned`;

    const lowSpace = freeBytes > 0 && newBytes > freeBytes;
    const spaceSub = freeBytes > 0 ? `${formatBytes(freeBytes)} free on destination` : "Destination free space";

    previewSummary.innerHTML = `
      <div class="ingest-stat-card">
        <span class="ingest-stat-label">New Photos</span>
        <span class="ingest-stat-value">${escapeHtml(String(newFiles))}</span>
        <span class="ingest-stat-sub" title="${escapeHtml(breakdownText)}">${escapeHtml(breakdownText)}</span>
      </div>
      <div class="ingest-stat-card">
        <span class="ingest-stat-label">Skipped Duplicates</span>
        <span class="ingest-stat-value">${escapeHtml(String(dupFiles))}</span>
        <span class="ingest-stat-sub">Already in Library (xxHash64)</span>
      </div>
      <div class="ingest-stat-card${lowSpace ? " is-warn" : ""}">
        <span class="ingest-stat-label">Space Needed</span>
        <span class="ingest-stat-value">${escapeHtml(formatBytes(newBytes))}</span>
        <span class="ingest-stat-sub" title="${escapeHtml(spaceSub)}">${escapeHtml(lowSpace ? `Low space! ${spaceSub}` : spaceSub)}</span>
      </div>
    `;

    const chunks = [];
    if (targetFolders.length > 0) {
      const folderPills = targetFolders
        .slice(0, 12)
        .map((f) => `<span class="ingest-folder-pill" title="${escapeHtml(String(f))}">${escapeHtml(String(f))}</span>`)
        .join("");
      const extraFolders = targetFolders.length > 12 ? `<span class="ingest-folder-pill">+${targetFolders.length - 12} more</span>` : "";
      chunks.push(`<div class="ingest-preview-folders">${folderPills}${extraFolders}</div>`);
    }

    const shownSamples = sampleItems.slice(0, MAX_SAMPLE_ITEMS);
    if (shownSamples.length > 0) {
      for (const item of shownSamples) {
        const name = String(
          item?.filename || item?.name || getFileBasename(item?.src || item?.source || item?.path || "")
        );
        const dest = String(item?.rel_dest || item?.target_folder || item?.dest || "");
        const isDup = Boolean(
          item?.is_duplicate || item?.duplicate || String(item?.status || "").toLowerCase() === "duplicate" || String(item?.status || "").toLowerCase() === "skip"
        );
        const badgeLabel = isDup ? "Skip (Dup)" : "Copy";
        chunks.push(`
          <div class="ingest-sample-row${isDup ? " is-dup" : ""}">
            <span class="ingest-sample-name" title="${escapeHtml(name)}">${escapeHtml(name)}</span>
            ${dest ? `<span class="ingest-sample-dest" title="${escapeHtml(dest)}">${escapeHtml(dest)}</span>` : ""}
            <span class="ingest-sample-badge ${isDup ? "is-dup" : "is-new"}">${escapeHtml(badgeLabel)}</span>
          </div>
        `);
      }
      if (totalFiles > shownSamples.length) {
        chunks.push(`<div class="ingest-preview-more">Showing first ${shownSamples.length} of ${totalFiles} files</div>`);
      }
    } else if (totalFiles === 0) {
      chunks.push(`<div class="ingest-preview-more">No supported photos or videos found in source folder.</div>`);
    }

    previewList.innerHTML = chunks.join("");
    previewBox.classList.remove("hidden");
  }

  async function runPreview() {
    if (running || previewing) return;
    const payload = getPayload();
    if (!payload.source_dir || !payload.dest_root) {
      showToast("Select both Source Folder and Destination Root first.", "warning");
      return;
    }
    previewing = true;
    if (btnPreview) btnPreview.textContent = "Scanning…";
    updateControlsState();
    try {
      const data = await apiFetch("/api/ingest/preview", {
        method: "POST",
        body: {
          source_dir: payload.source_dir,
          dest_root: payload.dest_root,
          event_name: payload.event_name,
          date_pattern: payload.date_pattern,
          include_videos: payload.include_videos,
          skip_duplicates: payload.skip_duplicates,
        },
      });
      renderPreview(data);
    } catch (err) {
      showToast(`Preview failed: ${err.message}`, "error");
    } finally {
      previewing = false;
      if (btnPreview) btnPreview.textContent = "Preview";
      updateControlsState();
    }
  }

  function updateProgressUI(done, total, currentFile) {
    if (!progressWrap || !progressLabel || !progressFill) return;
    progressWrap.classList.remove("hidden");
    const safeDone = Math.max(0, Number(done || 0));
    const safeTotal = Math.max(0, Number(total || 0));
    const pct = safeTotal > 0 ? Math.min(100, Math.round((safeDone / safeTotal) * 100)) : 0;
    progressFill.style.width = `${pct}%`;
    const fileLabel = currentFile ? ` — ${getFileBasename(currentFile)}` : "";
    if (safeTotal > 0) {
      progressLabel.textContent = `Importing ${safeDone} / ${safeTotal} (${pct}%)${fileLabel}`;
    } else {
      progressLabel.textContent = currentFile ? `Scanning ${getFileBasename(currentFile)}…` : "Scanning SD card…";
    }
  }

  async function handleIngestFinished(status) {
    running = false;
    stopPolling();
    updateControlsState();

    if (status?.error) {
      if (progressLabel) progressLabel.textContent = `Import failed: ${status.error}`;
      showToast(`Import failed: ${status.error}`, "error");
      return;
    }

    const result = status?.result || {};
    lastResult = result;
    const copied = Number(result.copied ?? result.imported ?? result.copied_files ?? result.new_files ?? 0);
    const skipped = Number(result.skipped_duplicates ?? result.duplicates_skipped ?? result.duplicate_files ?? 0);
    const cancelled = Boolean(result.cancelled);

    if (progressFill) progressFill.style.width = cancelled ? progressFill.style.width : "100%";
    if (progressLabel) {
      progressLabel.textContent = cancelled
        ? `Import cancelled — ${copied} copied, ${skipped} duplicates skipped.`
        : `Done — Imported ${copied} file${copied === 1 ? "" : "s"} (${skipped} duplicate${skipped === 1 ? "" : "s"} skipped).`;
    }

    const tplApplied = Number(result.xmp_template_applied ?? 0);
    const tplSuffix =
      tplApplied > 0
        ? ` · Applied "${String(result.xmp_template_name || "Template")}" to ${tplApplied} file${tplApplied === 1 ? "" : "s"}`
        : "";
    if (cancelled) {
      showToast(`Import cancelled (${copied} copied, ${skipped} duplicates skipped).`, "warning");
    } else {
      showToast(
        `Imported ${copied} file${copied === 1 ? "" : "s"} (${skipped} duplicate${skipped === 1 ? "" : "s"} skipped)${tplSuffix}`,
        "success"
      );
    }

    if (btnOpenShoot && (!cancelled || copied > 0 || result.root_id)) {
      btnOpenShoot.classList.remove("hidden");
    }

    try {
      await onIngestComplete?.(result);
    } catch {
      // Non-fatal refresh error
    }

    const ruleId = String(selectCullingRule?.value || "").trim();
    if (!cancelled && copied > 0 && ruleId) {
      try {
        const ruleRes = await apiFetch("/api/library/culling-rules/apply", {
          method: "POST",
          body: {
            rule_id: ruleId,
            root_id: result.root_id ?? null,
            limit: 1000,
          },
        });
        showToast(
          `Post-import rule "${ruleRes?.rule_name || ruleId}" matched ${ruleRes?.matched_count || 0} photo(s) (Ctrl+Z undoable).`,
          "info"
        );
      } catch (err) {
        showToast(`Post-import culling rule failed: ${err?.message || err}`, "warning");
      }
    }
  }

  async function pollStatus() {
    if (!running) return;
    try {
      const status = await apiFetch("/api/ingest/status");
      updateProgressUI(status?.done, status?.total, status?.current_file);
      if (status?.running === false) {
        await handleIngestFinished(status);
        return;
      }
    } catch (err) {
      running = false;
      stopPolling();
      updateControlsState();
      if (progressLabel) progressLabel.textContent = `Status check failed: ${err.message}`;
      showToast(`Could not check import status: ${err.message}`, "error");
      return;
    }
    if (running) {
      pollTimer = window.setTimeout(pollStatus, POLL_INTERVAL_MS);
    }
  }

  async function startIngest() {
    if (running || previewing) return;
    const payload = getPayload();
    if (!payload.source_dir || !payload.dest_root) {
      showToast("Select both Source Folder and Destination Root first.", "warning");
      return;
    }

    lastResult = null;
    if (btnOpenShoot) btnOpenShoot.classList.add("hidden");
    if (progressFill) progressFill.style.width = "0%";
    if (progressLabel) progressLabel.textContent = "Starting import…";
    if (progressWrap) progressWrap.classList.remove("hidden");

    running = true;
    updateControlsState();

    try {
      await apiFetch("/api/ingest/run", {
        method: "POST",
        body: payload,
      });
      pollTimer = window.setTimeout(pollStatus, POLL_INTERVAL_MS);
    } catch (err) {
      running = false;
      stopPolling();
      updateControlsState();
      if (progressLabel) progressLabel.textContent = `Could not start import: ${err.message}`;
      showToast(`Could not start import: ${err.message}`, "error");
    }
  }

  async function cancelIngest() {
    if (!running) return;
    if (btnCancel) btnCancel.disabled = true;
    if (progressLabel) progressLabel.textContent = "Cancelling import…";
    try {
      await apiFetch("/api/ingest/cancel", { method: "POST" });
    } catch (err) {
      showToast(`Could not cancel import: ${err.message}`, "error");
    } finally {
      if (btnCancel) btnCancel.disabled = false;
    }
  }

  async function browseInto(targetInput) {
    if (!targetInput || running || typeof onBrowseFolder !== "function") return;
    const picked = await onBrowseFolder();
    if (picked) {
      targetInput.value = picked;
      resetPreview();
      updateControlsState();
      targetInput.focus();
    }
  }

  function open(defaultDestRoot = "") {
    if (!modal) return;
    previousFocus =
      document.activeElement && document.activeElement !== document.body
        ? document.activeElement
        : null;
    if (inputDest && !cleanPath(inputDest.value) && defaultDestRoot) {
      inputDest.value = String(defaultDestRoot);
    }
    if (!running) {
      lastResult = null;
      if (btnOpenShoot) btnOpenShoot.classList.add("hidden");
      if (progressWrap) progressWrap.classList.add("hidden");
      if (progressFill) progressFill.style.width = "0%";
    }
    modal.classList.remove("hidden");
    updateControlsState();
    loadDrives();
    loadXmpTemplates();
    if (selectCullingRule) {
      apiFetch("/api/library/culling-rules")
        .then((data) => {
          const prev = selectCullingRule.value;
          const allRules = [...(data?.presets || []), ...(data?.rules || [])];
          selectCullingRule.innerHTML =
            `<option value="">None (skip automatic culling rule)</option>` +
            allRules
              .map((r) => `<option value="${escapeHtml(r.id || "")}">${escapeHtml(r.name || r.id || "")}</option>`)
              .join("");
          if (prev) selectCullingRule.value = prev;
        })
        .catch(() => {});
    }
    if (!cleanPath(inputSource?.value)) {
      inputSource?.focus();
    } else if (!cleanPath(inputDest?.value)) {
      inputDest?.focus();
    } else {
      inputEvent?.focus();
    }
  }

  function close() {
    if (!modal || !isOpen()) return;
    if (running) {
      showToast("Import is running — click Cancel Import to stop.", "info");
      return;
    }
    stopPolling();
    modal.classList.add("hidden");
    const prev = previousFocus;
    previousFocus = null;
    if (prev && typeof prev.focus === "function" && document.contains(prev)) {
      try {
        prev.focus({ preventScroll: true });
      } catch {
        prev.focus();
      }
    }
  }

  function bindEvents() {
    if (bound) return;
    bound = true;

    btnCloseX?.addEventListener("click", close);
    btnClose?.addEventListener("click", close);
    modal?.addEventListener("click", (e) => {
      if (e.target === modal) close();
    });

    driveChips?.addEventListener("click", (e) => {
      if (running) return;
      const chip = e.target.closest("[data-ingest-drive-path]");
      if (!chip || !inputSource) return;
      const path = String(chip.dataset.ingestDrivePath || "").trim();
      if (!path) return;
      inputSource.value = path;
      resetPreview();
      updateControlsState();
    });

    btnBrowseSource?.addEventListener("click", () => browseInto(inputSource));
    btnBrowseDest?.addEventListener("click", () => browseInto(inputDest));

    const handleInputChange = () => {
      updateControlsState();
    };
    inputSource?.addEventListener("input", handleInputChange);
    inputDest?.addEventListener("input", handleInputChange);

    btnPreview?.addEventListener("click", () => runPreview());
    btnStart?.addEventListener("click", () => startIngest());
    btnCancel?.addEventListener("click", () => cancelIngest());
    btnOpenShoot?.addEventListener("click", async () => {
      const res = lastResult;
      close();
      try {
        await onOpenImportedShoot?.(res);
      } catch (err) {
        showToast(`Could not open imported shoot: ${err.message}`, "error");
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && isOpen() && !running) {
        e.preventDefault();
        e.stopPropagation();
        close();
      }
    });
  }

  return {
    open,
    close,
    isOpen,
    bindEvents,
  };
}
