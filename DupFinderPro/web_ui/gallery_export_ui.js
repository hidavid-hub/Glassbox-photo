/**
 * GlassBox Photo — Unified Export Modal (Photo Files, Offline Web Gallery & Print Contact Sheet)
 * Zero-build ES module, strict CSP compliant (zero inline handlers, zero native dialogs).
 */
import { apiFetch as defaultApiFetch, escapeHtml, formatBytes, getFileBasename, t } from "./utils.js";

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
  const htmlOptionsBox = document.getElementById("gallery-html-options");
  const privacyOptionsBox = document.getElementById("gallery-privacy-options");
  const selectPrivacyPreset = document.getElementById("select-privacy-preset");
  const selectPrintDpiPreset = document.getElementById("select-print-dpi-preset");
  const btnPrintDpiCheck = document.getElementById("btn-run-print-dpi-check");
  const printDpiResult = document.getElementById("print-dpi-check-result");
  const chkPrivacyStrip = document.getElementById("chk-privacy-strip-exif");
  const chkPrivacyWatermark = document.getElementById("chk-privacy-watermark");
  const watermarkFieldsBox = document.getElementById("privacy-watermark-fields");
  const inputWatermarkText = document.getElementById("input-privacy-watermark-text");
  const selectWatermarkPos = document.getElementById("select-privacy-watermark-pos");
  const btnRun = document.getElementById("btn-gallery-export-run");
  const resultBanner = document.getElementById("gallery-export-result");

  let targetPaths = [];
  let targetCollectionId = null;
  let targetScope = "paths";
  let selectedLayout = "privacy_web";
  let exporting = false;
  let lastSavedPath = "";
  let printCheckItems = [];
  let printCheckIndex = 0;

  function isOpen() {
    return Boolean(modal && !modal.classList.contains("hidden"));
  }

  function getRunButtonLabel(layout) {
    if (layout === "contact_sheet") return t("export.btn.sheet", "Create Contact Sheet");
    if (layout === "privacy_web") return t("export.btn.files", "Export Photo Files");
    return t("export.btn.gallery", "Create Offline Gallery");
  }

  function updateLayoutUI(layout) {
    selectedLayout =
      layout === "contact_sheet"
        ? "contact_sheet"
        : layout === "gallery"
          ? "gallery"
          : "privacy_web";
    if (layoutSelect) {
      layoutSelect.querySelectorAll("[data-layout]").forEach((btn) => {
        const active = btn.dataset.layout === selectedLayout;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    htmlOptionsBox?.classList.toggle("hidden", selectedLayout === "privacy_web");
    privacyOptionsBox?.classList.toggle("hidden", selectedLayout !== "privacy_web");
    if (layoutHint) {
      layoutHint.textContent =
        selectedLayout === "contact_sheet"
          ? t(
              "export.hint.sheet",
              "Print-ready A4 / Letter overview sheet with EXIF & star ratings (use browser Print → Save as PDF)."
            )
          : selectedLayout === "privacy_web"
            ? t(
                "export.hint.files",
                "Export sRGB JPEG/WebP copies to a folder with GPS & serial numbers stripped, optional watermark, and Print DPI check."
              )
            : t(
                "export.hint.gallery",
                "Single self-contained offline .html gallery with lightbox, keyboard navigation, and favorites export — no server needed."
              );
    }
    if (btnRun && !exporting) {
      btnRun.textContent = getRunButtonLabel(selectedLayout);
    }
  }

  let printPreviewToken = 0;

  function buildPrintThumbUrl(filePath) {
    return `/api/thumbnail?path=${encodeURIComponent(String(filePath || ""))}&size=512`;
  }

  function preloadPrintThumb(index) {
    const it = printCheckItems[index];
    if (!it?.path) return;
    const pre = new Image();
    pre.src = buildPrintThumbUrl(it.path);
  }

  function applyPrintPreviewItem(item, idx, total, lowCount) {
    const cb = item.crop_box || { x: 0, y: 0, w: 1, h: 1 };
    const sb = item.safe_box || cb;
    const pct = (v) => `${Math.max(0, Math.min(100, Number(v || 0) * 100)).toFixed(2)}%`;

    const verdictCls =
      item.verdict === "excellent"
        ? "is-excellent"
        : item.verdict === "good"
          ? "is-good"
          : item.verdict === "acceptable_wall"
            ? "is-acceptable"
            : "is-low";

    const titleEl = printDpiResult?.querySelector("[data-print-title]");
    const subEl = printDpiResult?.querySelector("[data-print-sub]");
    const pagerEl = printDpiResult?.querySelector("[data-print-pager]");
    const btnPrev = printDpiResult?.querySelector("#btn-print-prev");
    const btnNext = printDpiResult?.querySelector("#btn-print-next");
    const pageLabel = printDpiResult?.querySelector("[data-print-page]");
    const imgEl = printDpiResult?.querySelector(".print-preview-img");
    const cropEl = printDpiResult?.querySelector(".print-preview-crop-box");
    const dimBadgeEl = printDpiResult?.querySelector(".print-preview-dim-badge");
    const safeEl = printDpiResult?.querySelector(".print-preview-safe-box");
    const metricsEl = printDpiResult?.querySelector(".print-preview-metrics");
    const legendEl = printDpiResult?.querySelector(".print-preview-legend");
    const warningsEl = printDpiResult?.querySelector(".print-preview-warnings");

    if (titleEl) {
      titleEl.textContent = item.filename || "";
      titleEl.title = item.filename || "";
    }
    if (subEl) {
      subEl.textContent = `${item.width_cm}×${item.height_cm} cm · ${item.bleed_mm} mm Bleed${total > 1 ? ` · ${lowCount} low-res` : ""}`;
    }
    if (pagerEl) {
      pagerEl.classList.toggle("hidden", total <= 1);
    }
    if (pageLabel) pageLabel.textContent = `${idx + 1} / ${total}`;
    if (btnPrev) btnPrev.disabled = idx <= 0;
    if (btnNext) btnNext.disabled = idx >= total - 1;

    const applyBoxesAndMetrics = () => {
      if (cropEl) {
        cropEl.className = `print-preview-crop-box ${verdictCls}`;
        cropEl.style.left = pct(cb.x);
        cropEl.style.top = pct(cb.y);
        cropEl.style.width = pct(cb.w);
        cropEl.style.height = pct(cb.h);
      }
      if (dimBadgeEl) {
        dimBadgeEl.textContent = `${item.width_cm} × ${item.height_cm} cm`;
      }
      if (safeEl) {
        safeEl.style.left = pct(sb.x);
        safeEl.style.top = pct(sb.y);
        safeEl.style.width = pct(sb.w);
        safeEl.style.height = pct(sb.h);
      }
      if (metricsEl) {
        metricsEl.innerHTML = `
          <span class="print-dpi-pill ${verdictCls}">${item.effective_dpi} DPI &middot; ${escapeHtml(item.verdict_label)}</span>
          <span class="print-metric-chip">Crop: ${item.crop_loss_pct}%</span>
          <span class="print-metric-chip">${item.source_width_px}&times;${item.source_height_px} &rarr; ${item.cropped_width_px}&times;${item.cropped_height_px} px</span>
        `;
      }
      if (legendEl) {
        legendEl.innerHTML = `
          <span><i class="legend-swatch is-trim"></i>Trim (${item.width_cm}&times;${item.height_cm} cm)</span>
          <span><i class="legend-swatch is-safe"></i>Safe Area (${item.bleed_mm} mm Bleed)</span>
          <span><i class="legend-swatch is-cut"></i>Cropped Off</span>
        `;
      }
      if (warningsEl) {
        const hasWarn = Array.isArray(item.warnings) && item.warnings.length > 0;
        warningsEl.classList.toggle("hidden", !hasWarn);
        warningsEl.innerHTML = hasWarn
          ? item.warnings.map((w) => `<span>&#9888; ${escapeHtml(w)}</span>`).join("")
          : "";
      }
    };

    const nextUrl = buildPrintThumbUrl(item.path);
    if (!imgEl || imgEl.dataset.srcUrl === nextUrl) {
      applyBoxesAndMetrics();
    } else {
      const token = ++printPreviewToken;
      const loader = new Image();
      loader.onload = () => {
        if (token !== printPreviewToken) return;
        imgEl.src = nextUrl;
        imgEl.alt = item.filename || "";
        imgEl.dataset.srcUrl = nextUrl;
        applyBoxesAndMetrics();
      };
      loader.onerror = () => {
        if (token !== printPreviewToken) return;
        imgEl.src = nextUrl;
        imgEl.alt = item.filename || "";
        imgEl.dataset.srcUrl = nextUrl;
        applyBoxesAndMetrics();
      };
      loader.src = nextUrl;
    }

    // Preload immediate neighbors so ◀ / ▶ switches in 0 ms without flicker
    preloadPrintThumb(idx + 1);
    preloadPrintThumb(idx - 1);
  }

  function renderPrintPreview() {
    if (!printDpiResult) return;
    if (!printCheckItems.length) {
      printDpiResult.classList.add("hidden");
      printDpiResult.innerHTML = "";
      return;
    }
    const idx = Math.max(0, Math.min(printCheckItems.length - 1, printCheckIndex));
    printCheckIndex = idx;
    const item = printCheckItems[idx];
    const total = printCheckItems.length;
    const lowCount = printCheckItems.filter((it) => it.verdict === "low_res_warning").length;

    if (!printDpiResult.querySelector(".print-preview-card")) {
      printDpiResult.innerHTML = `
        <div class="print-preview-card">
          <div class="print-preview-header">
            <div class="print-preview-title-block">
              <div class="gallery-export-result-title" data-print-title></div>
              <div class="print-preview-sub" data-print-sub></div>
            </div>
            <div class="print-preview-pager hidden" data-print-pager>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-print-prev" title="Previous photo" aria-label="Previous photo">&#9664;</button>
              <span data-print-page>1 / 1</span>
              <button type="button" class="btn btn-secondary btn-xs" id="btn-print-next" title="Next photo" aria-label="Next photo">&#9654;</button>
            </div>
          </div>
          <div class="print-preview-stage-wrap">
            <div class="print-preview-stage">
              <img class="print-preview-img" alt="" />
              <div class="print-preview-crop-box">
                <span class="print-preview-dim-badge"></span>
              </div>
              <div class="print-preview-safe-box"></div>
            </div>
          </div>
          <div class="print-preview-metrics"></div>
          <div class="print-preview-legend"></div>
          <div class="print-preview-warnings hidden"></div>
        </div>
      `;
      printDpiResult.querySelector("#btn-print-prev")?.addEventListener("click", () => {
        if (printCheckIndex > 0) {
          printCheckIndex -= 1;
          renderPrintPreview();
        }
      });
      printDpiResult.querySelector("#btn-print-next")?.addEventListener("click", () => {
        if (printCheckIndex < printCheckItems.length - 1) {
          printCheckIndex += 1;
          renderPrintPreview();
        }
      });
    }

    printDpiResult.classList.remove("hidden");
    applyPrintPreviewItem(item, idx, total, lowCount);
  }

  async function runPrintDpiCheck() {
    if (!targetPaths.length) {
      showToast("Select photos first to check Print DPI.", "warning");
      return;
    }
    if (btnPrintDpiCheck) btnPrintDpiCheck.disabled = true;
    try {
      const presetId = String(selectPrintDpiPreset?.value || "20x30");
      const res = await apiFetch("/api/export/print-check", {
        method: "POST",
        body: { paths: targetPaths, preset_id: presetId, bleed_mm: 3.0 },
      });
      printCheckItems = Array.isArray(res?.items) ? res.items : [];
      if (printCheckIndex >= printCheckItems.length) {
        printCheckIndex = 0;
      }
      renderPrintPreview();
    } catch (err) {
      showToast(`Print DPI check failed: ${err.message}`, "error");
    } finally {
      if (btnPrintDpiCheck) btnPrintDpiCheck.disabled = false;
    }
  }

  chkPrivacyWatermark?.addEventListener("change", () => {
    watermarkFieldsBox?.classList.toggle("hidden", !chkPrivacyWatermark.checked);
  });
  selectPrivacyPreset?.addEventListener("change", () => {
    if (chkPrivacyWatermark) {
      chkPrivacyWatermark.checked = selectPrivacyPreset.value === "client_preview_watermark";
      watermarkFieldsBox?.classList.toggle("hidden", !chkPrivacyWatermark.checked);
    }
  });
  selectPrintDpiPreset?.addEventListener("change", () => {
    if (isOpen() && targetPaths.length > 0) {
      runPrintDpiCheck();
    }
  });
  btnPrintDpiCheck?.addEventListener("click", runPrintDpiCheck);

  function hideResultBanner() {
    lastSavedPath = "";
    printCheckItems = [];
    printCheckIndex = 0;
    if (printDpiResult) {
      printDpiResult.classList.add("hidden");
      printDpiResult.innerHTML = "";
    }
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

  function renderResultBanner({ savedPath, photoCount, sizeBytes, isFolder = false }) {
    if (!resultBanner) return;
    lastSavedPath = String(savedPath || "").trim();
    const filename = getFileBasename(lastSavedPath) || (isFolder ? "Export Folder" : "gallery.html");
    const metaParts = [];
    if (Number.isFinite(photoCount) && photoCount > 0) {
      metaParts.push(`${photoCount} photo${photoCount === 1 ? "" : "s"}`);
    }
    if (Number.isFinite(sizeBytes) && sizeBytes > 0) {
      metaParts.push(formatBytes(sizeBytes));
    }
    const metaText = metaParts.join(" · ");

    const actionsHtml = isFolder
      ? `<button type="button" class="btn btn-primary btn-xs" id="btn-gallery-result-folder" title="Open destination folder in Explorer">${escapeHtml(t("export.open_export_folder", "Open Export Folder"))}</button>`
      : `<button type="button" class="btn btn-primary btn-xs" id="btn-gallery-result-open" title="Open exported HTML file in your default browser">${escapeHtml(t("export.open_browser", "Open in Browser"))}</button>
        <button type="button" class="btn btn-secondary btn-xs" id="btn-gallery-result-folder" title="Show exported file in Explorer">${escapeHtml(t("export.open_folder", "Show in Folder"))}</button>`;

    resultBanner.innerHTML = `
      <div class="gallery-export-result-info">
        <div class="gallery-export-result-title" title="${escapeHtml(lastSavedPath)}">${escapeHtml(filename)}</div>
        <div class="gallery-export-result-meta">${escapeHtml(metaText || "Export completed")}</div>
      </div>
      <div class="gallery-export-result-actions">
        ${actionsHtml}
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
      if (selectedLayout === "privacy_web") {
        if (!targetPaths.length) {
          showToast("Select specific photos for Privacy-Safe Web Export.", "warning");
          return;
        }
        const presetId = String(selectPrivacyPreset?.value || "web_2048_no_gps");
        const wmOn = Boolean(chkPrivacyWatermark?.checked);
        const wmText = String(inputWatermarkText?.value || "").trim();
        const res = await apiFetch("/api/export/privacy-batch", {
          method: "POST",
          body: {
            paths: targetPaths,
            preset_id: presetId,
            strip_all_exif: Boolean(chkPrivacyStrip?.checked ?? true),
            strip_gps: true,
            strip_serials: true,
            copyright_notice: wmText,
            watermark_enabled: wmOn,
            watermark_text: wmText,
            watermark_position: String(selectWatermarkPos?.value || "bottom_right"),
          },
        });
        const outDir = String(res?.output_dir || "").trim();
        const cnt = Number(res?.exported_count || 0);
        if (outDir) {
          renderResultBanner({ savedPath: outDir, photoCount: cnt, sizeBytes: 0, isFolder: true });
        }
        showToast(`Photo export complete: ${cnt} file${cnt === 1 ? "" : "s"} saved.`, "success");
        return;
      }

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
        btnRun.textContent = getRunButtonLabel(selectedLayout);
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

    const initialLayout =
      opts?.layout === "contact_sheet"
        ? "contact_sheet"
        : opts?.layout === "gallery"
          ? "gallery"
          : "privacy_web";
    updateLayoutUI(initialLayout);
    hideResultBanner();

    if (btnRun) {
      btnRun.disabled = false;
    }

    modal.classList.remove("hidden");
    if (initialLayout !== "privacy_web") {
      inputTitle?.focus();
      inputTitle?.select();
    } else {
      selectPrivacyPreset?.focus();
    }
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
