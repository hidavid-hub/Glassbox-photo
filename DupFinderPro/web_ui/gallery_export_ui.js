/**
 * DupFinder Pro — Offline HTML Proofing Gallery & Print Contact Sheet Export Modal
 * Zero-build ES module, strict CSP compliant (zero inline handlers, zero native dialogs).
 */
import { apiFetch as defaultApiFetch, escapeHtml, formatBytes, getFileBasename } from "./utils.js";

const DEFAULT_TITLE = "Photo Selection";
const DEFAULT_QUALITY = 82;

export function createGalleryExportController(options = {}) {
  const apiFetch = options.apiFetch || defaultApiFetch;
  const showToast = options.showToast || (() => {});

  const modal = document.getElementById("gallery-export-modal");
  const btnClose = document.getElementById("btn-gallery-export-close");
  const btnCancel = document.getElementById("btn-gallery-export-cancel");
  const scopePill = document.getElementById("gallery-export-scope-pill");
  const inputTitle = document.getElementById("input-gallery-title");
  const layoutSelect = document.getElementById("gallery-layout-select");
  const layoutHint = document.getElementById("gallery-layout-hint");
  const selectMaxDim = document.getElementById("select-gallery-maxdim");
  const selectCols = document.getElementById("select-gallery-cols");
  const chkExif = document.getElementById("chk-gallery-exif");
  const btnRun = document.getElementById("btn-gallery-export-run");
  const resultBanner = document.getElementById("gallery-export-result");

  let targetPaths = [];
  let targetCollectionId = null;
  let targetScope = "paths";
  let selectedLayout = "gallery";
  let exporting = false;
  let lastSavedPath = "";

  function isOpen() {
    return Boolean(modal && !modal.classList.contains("hidden"));
  }

  function updateLayoutUI(layout) {
    selectedLayout = layout === "contact_sheet" ? "contact_sheet" : "gallery";
    if (layoutSelect) {
      layoutSelect.querySelectorAll("[data-layout]").forEach((btn) => {
        const active = btn.dataset.layout === selectedLayout;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    if (layoutHint) {
      layoutHint.textContent =
        selectedLayout === "contact_sheet"
          ? "Print-ready A4 / Letter contact sheet with clean margins and page breaks (use browser Print → Save as PDF)."
          : "Self-contained offline HTML proofing gallery with lightbox, keyboard navigation, and client pick export.";
    }
    if (btnRun && !exporting) {
      btnRun.textContent =
        selectedLayout === "contact_sheet" ? "Export Contact Sheet (.html)" : "Export HTML Gallery";
    }
  }

  function hideResultBanner() {
    lastSavedPath = "";
    if (resultBanner) {
      resultBanner.classList.add("hidden");
      resultBanner.innerHTML = "";
    }
  }

  async function openExternalPath(path, target) {
    const cleanPath = String(path || "").trim();
    if (!cleanPath) return;
    try {
      await apiFetch("/api/actions/open", {
        method: "POST",
        body: { path: cleanPath, target },
      });
    } catch (err) {
      showToast(`Could not open ${target === "folder" ? "folder" : "gallery"}: ${err.message}`, "error");
    }
  }

  function renderResultBanner({ savedPath, photoCount, sizeBytes }) {
    if (!resultBanner) return;
    lastSavedPath = String(savedPath || "").trim();
    const filename = getFileBasename(lastSavedPath) || "gallery.html";
    const metaParts = [];
    if (Number.isFinite(photoCount) && photoCount > 0) {
      metaParts.push(`${photoCount} photo${photoCount === 1 ? "" : "s"}`);
    }
    if (Number.isFinite(sizeBytes) && sizeBytes > 0) {
      metaParts.push(formatBytes(sizeBytes));
    }
    const metaText = metaParts.join(" · ");

    resultBanner.innerHTML = `
      <div class="gallery-export-result-info">
        <div class="gallery-export-result-title" title="${escapeHtml(lastSavedPath)}">${escapeHtml(filename)}</div>
        <div class="gallery-export-result-meta">${escapeHtml(metaText || "Export completed")}</div>
      </div>
      <div class="gallery-export-result-actions">
        <button type="button" class="btn btn-primary btn-xs" id="btn-gallery-result-open">Open in Browser</button>
        <button type="button" class="btn btn-secondary btn-xs" id="btn-gallery-result-folder">Show in Folder</button>
      </div>
    `;
    resultBanner.classList.remove("hidden");

    const btnOpen = resultBanner.querySelector("#btn-gallery-result-open");
    const btnFolder = resultBanner.querySelector("#btn-gallery-result-folder");
    btnOpen?.addEventListener("click", () => openExternalPath(lastSavedPath, "file"));
    btnFolder?.addEventListener("click", () => openExternalPath(lastSavedPath, "folder"));
  }

  async function runExport() {
    if (exporting) return;
    const hasTargets =
      targetPaths.length > 0 || targetCollectionId !== null || targetScope === "winners";
    if (!hasTargets) {
      showToast("No photos selected to export.", "warning");
      return;
    }

    const title = String(inputTitle?.value || "").trim() || DEFAULT_TITLE;
    const maxDimRaw = Number.parseInt(String(selectMaxDim?.value || "1200"), 10);
    const maxDim = Number.isFinite(maxDimRaw) && maxDimRaw > 0 ? maxDimRaw : 1200;
    const colsRaw = Number.parseInt(String(selectCols?.value || "4"), 10);
    const columns = Number.isFinite(colsRaw) && colsRaw >= 1 ? colsRaw : 4;
    const includeExif = chkExif ? Boolean(chkExif.checked) : true;

    exporting = true;
    hideResultBanner();
    if (btnRun) {
      btnRun.disabled = true;
      btnRun.textContent = "Exporting…";
    }

    try {
      const res = await apiFetch("/api/export/gallery", {
        method: "POST",
        body: {
          paths: targetPaths,
          collection_id: targetCollectionId,
          scope: targetScope === "winners" ? "winners" : null,
          title,
          layout: selectedLayout,
          max_dim: maxDim,
          quality: DEFAULT_QUALITY,
          include_exif: includeExif,
          columns,
        },
      });

      const savedPath = String(res?.path || res?.saved_path || res?.output_path || "").trim();
      const photoCount = Number(res?.count ?? res?.photo_count ?? res?.exported_count ?? targetPaths.length);
      const sizeBytes = Number(res?.size_bytes ?? res?.size ?? res?.file_size ?? 0);

      if (savedPath) {
        renderResultBanner({ savedPath, photoCount, sizeBytes });
      }
      const label = selectedLayout === "contact_sheet" ? "Contact sheet" : "HTML gallery";
      showToast(
        savedPath
          ? `${label} exported: ${getFileBasename(savedPath)}`
          : `${label} exported successfully.`,
        "success"
      );
    } catch (err) {
      showToast(`Gallery export failed: ${err.message}`, "error");
    } finally {
      exporting = false;
      if (btnRun) {
        btnRun.disabled = false;
        btnRun.textContent =
          selectedLayout === "contact_sheet" ? "Export Contact Sheet (.html)" : "Export HTML Gallery";
      }
    }
  }

  function open(opts = {}) {
    if (!modal) return;
    const rawPaths = Array.isArray(opts?.paths) ? opts.paths : [];
    const seen = new Set();
    const cleanPaths = [];
    for (const p of rawPaths) {
      const s = String(p || "").trim();
      if (s && !seen.has(s)) {
        seen.add(s);
        cleanPaths.push(s);
      }
    }

    const colId = opts?.collectionId ?? opts?.collection_id ?? null;
    const colName = String(opts?.collectionName || opts?.collection_name || "").trim();
    const scope =
      String(opts?.scope || "").trim() || (colId !== null ? "collection" : "paths");

    if (!cleanPaths.length && colId === null && scope !== "winners") {
      showToast("No photos available to export.", "info");
      return;
    }

    targetPaths = cleanPaths;
    targetCollectionId = colId;
    targetScope = scope;

    let label = String(opts?.scopeLabel || "").trim();
    if (!label) {
      if (scope === "winners") {
        label = "★ Winners";
      } else if (colId !== null) {
        label = colName ? `Album: ${colName}` : `Album #${colId}`;
      } else {
        label = `${cleanPaths.length} selected photo${cleanPaths.length === 1 ? "" : "s"}`;
      }
    }
    if (scopePill) {
      scopePill.textContent = label;
    }

    if (inputTitle) {
      const suggested = String(opts?.defaultTitle || "").trim() || colName || DEFAULT_TITLE;
      inputTitle.value = suggested;
    }

    updateLayoutUI(opts?.layout === "contact_sheet" ? "contact_sheet" : "gallery");
    hideResultBanner();

    if (btnRun) {
      btnRun.disabled = false;
    }

    modal.classList.remove("hidden");
    inputTitle?.focus();
    inputTitle?.select();
  }

  function close() {
    if (!modal) return;
    modal.classList.add("hidden");
  }

  function bindEvents() {
    btnClose?.addEventListener("click", close);
    btnCancel?.addEventListener("click", close);
    modal?.addEventListener("click", (e) => {
      if (e.target === modal) close();
    });
    layoutSelect?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-layout]");
      if (!btn || exporting) return;
      updateLayoutUI(btn.dataset.layout);
    });
    inputTitle?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        runExport();
      }
    });
    btnRun?.addEventListener("click", () => {
      runExport();
    });
  }

  return {
    open,
    close,
    isOpen,
    bindEvents,
  };
}
