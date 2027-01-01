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
  const onXmpSynced = typeof options.onXmpSynced === "function" ? options.onXmpSynced : null;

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
  const proofingOptionsBox = document.getElementById("gallery-proofing-options");
  const inputProofingTitle = document.getElementById("input-proofing-title");
  const inputProofingPin = document.getElementById("input-proofing-pin");
  const proofingLanResult = document.getElementById("proofing-lan-result");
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
    if (layout === "client_proofing") return "Start LAN Proofing Session";
    return t("export.btn.gallery", "Create Offline Gallery");
  }

  function updateLayoutUI(layout) {
    selectedLayout =
      layout === "contact_sheet"
        ? "contact_sheet"
        : layout === "gallery"
          ? "gallery"
          : layout === "client_proofing"
            ? "client_proofing"
            : "privacy_web";
    if (layoutSelect) {
      layoutSelect.querySelectorAll("[data-layout]").forEach((btn) => {
        const active = btn.dataset.layout === selectedLayout;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    htmlOptionsBox?.classList.toggle("hidden", selectedLayout === "privacy_web" || selectedLayout === "client_proofing");
    privacyOptionsBox?.classList.toggle("hidden", selectedLayout !== "privacy_web");
    proofingOptionsBox?.classList.toggle("hidden", selectedLayout !== "client_proofing");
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
            : selectedLayout === "client_proofing"
              ? "Start a read-only local Wi-Fi proofing gallery with scannable QR code & optional PIN (zero cloud, zero delete access)."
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
    if (proofingLanResult) {
      proofingLanResult.classList.add("hidden");
      proofingLanResult.innerHTML = "";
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
      if (selectedLayout === "client_proofing") {
        if (!targetPaths.length) {
          showToast("Select photos first to start a Client Proofing session.", "warning");
          return;
        }
        const pTitle = String(inputProofingTitle?.value || title || "Client Proofing").trim();
        const pPin = String(inputProofingPin?.value || "").trim();
        const res = await apiFetch("/api/proofing/sessions", {
          method: "POST",
          body: { title: pTitle, paths: targetPaths, pin: pPin || null },
        });
        const sess = res?.session || {};
        const token = String(sess.token || "").trim();
        const lanUrl = String(res?.lan_url || `${window.location.origin}/proofing/${encodeURIComponent(token)}`);
        if (proofingLanResult && token) {
          proofingLanResult.innerHTML = `
            <div style="display:flex;flex-direction:column;gap:10px;width:100%;">
              <div style="display:flex;gap:14px;align-items:center;width:100%;flex-wrap:wrap;">
                <img src="/api/proofing/sessions/${encodeURIComponent(token)}/qr.svg" alt="LAN Proofing QR Code" style="width:136px;height:136px;background:#fff;padding:6px;border-radius:8px;flex-shrink:0;" />
                <div style="flex:1;min-width:200px;display:flex;flex-direction:column;gap:6px;">
                  <div class="gallery-export-result-title">${escapeHtml(pTitle)} (${targetPaths.length} photos)</div>
                  <div style="font-size:11.5px;color:var(--text-secondary);word-break:break-all;">${escapeHtml(lanUrl)}</div>
                  <div style="font-size:11px;color:var(--text-muted);line-height:1.35;">${escapeHtml(t("proofing.liveHint", "Live while GlassBox Photo is open — restarting the app generates a fresh LAN port & QR code."))}</div>
                  <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;">
                    <button type="button" class="btn btn-primary btn-xs" id="btn-proofing-modal-open">Open</button>
                    <button type="button" class="btn btn-secondary btn-xs" id="btn-proofing-modal-copy">${escapeHtml(t("proofing.copyLanUrl", "Copy LAN URL"))}</button>
                    <button type="button" class="btn btn-secondary btn-xs" id="btn-proofing-modal-votes">${escapeHtml(t("proofing.refreshVotes", "Refresh Votes"))}</button>
                    <button type="button" class="btn btn-secondary btn-xs" id="btn-proofing-modal-sync">${escapeHtml(t("proofing.syncAccepted", "Sync Accepted → .xmp"))}</button>
                    <button type="button" class="btn btn-secondary btn-xs" id="btn-proofing-modal-offline" title="Export a self-contained offline HTML proofing gallery to email or send on USB">Export Offline HTML</button>
                    <button type="button" class="btn btn-secondary btn-xs" id="btn-proofing-modal-import-json" title="Import a client's offline feedback .json file into this proofing session">Import Client JSON…</button>
                    <button type="button" class="btn btn-accent-soft btn-xs" id="btn-proofing-modal-export-favs" title="Export ♥ Favorites &amp; top-rated photos via the privacy-safe web pipeline">Export ♥ Favorites</button>
                    <input type="file" accept=".json,application/json" id="input-proofing-import-json" class="hidden" />
                  </div>
                </div>
              </div>
              <div id="proofing-votes-list" class="proofing-votes-panel" style="display:none;"></div>
            </div>
          `;
          proofingLanResult.classList.remove("hidden");
          const votesBox = proofingLanResult.querySelector("#proofing-votes-list");
          const btnSyncXmp = proofingLanResult.querySelector("#btn-proofing-modal-sync");
          /** @type {Map<string, "accept" | "reject">} */
          const voteDecisions = new Map();
          let lastVotedItems = [];
          let previewItem = null;

          const updateSyncButtonLabel = () => {
            if (!btnSyncXmp) return;
            const baseLabel = t("proofing.syncAccepted", "Sync Accepted → .xmp");
            if (!lastVotedItems.length) {
              btnSyncXmp.textContent = baseLabel;
              btnSyncXmp.disabled = false;
              return;
            }
            const acceptedCount = lastVotedItems.filter(
              (it) => voteDecisions.get(String(it.photo_id || "")) !== "reject"
            ).length;
            btnSyncXmp.textContent = `${baseLabel} (${acceptedCount})`;
            btnSyncXmp.disabled = acceptedCount === 0;
          };

          const renderVotesPanel = () => {
            if (!votesBox) return;
            const voted = lastVotedItems;
            if (!voted.length) {
              votesBox.innerHTML = `<div class="proofing-votes-empty">No votes received yet — once someone taps ♥, ★, or adds a note on their phone, click <strong>${escapeHtml(t("proofing.refreshVotes", "Refresh Votes"))}</strong>.</div>`;
              votesBox.style.display = "block";
              updateSyncButtonLabel();
              return;
            }

            const favCnt = voted.filter((it) => it.vote?.favorite).length;
            const ratedCnt = voted.filter((it) => Number(it.vote?.rating || 0) > 0).length;
            const noteCnt = voted.filter((it) => String(it.vote?.note || "").trim()).length;
            const acceptedCnt = voted.filter(
              (it) => voteDecisions.get(String(it.photo_id || "")) !== "reject"
            ).length;

            const previewHtml = previewItem
              ? `<div class="proofing-vote-preview-box">
                  <img src="/api/thumbnail?path=${encodeURIComponent(previewItem.path || "")}&size=512" alt="${escapeHtml(previewItem.filename || "")}" />
                  <div class="proofing-vote-preview-meta">
                    <strong>${escapeHtml(previewItem.filename || previewItem.photo_id)}</strong>
                    <button type="button" class="btn btn-secondary btn-xs" data-vote-action="close-preview">${escapeHtml(t("proofing.closePreview", "Close Preview"))}</button>
                  </div>
                </div>`
              : "";

            const rows = voted
              .map((it) => {
                const pid = String(it.photo_id || "");
                const v = it.vote || {};
                const decision = voteDecisions.get(pid) === "reject" ? "reject" : "accept";
                const isRejected = decision === "reject";
                const thumbUrl = it.path
                  ? `/api/thumbnail?path=${encodeURIComponent(it.path)}&size=128`
                  : "";
                const fav = v.favorite
                  ? `<span class="proofing-vote-heart" title="Favorite">&#9829;</span>`
                  : "";
                const stars =
                  Number(v.rating || 0) > 0
                    ? `<span class="proofing-vote-stars" title="${Number(v.rating)} stars">${"★".repeat(Number(v.rating))}</span>`
                    : "";
                const who = v.reviewer
                  ? `<span class="proofing-vote-reviewer">by ${escapeHtml(v.reviewer)}</span>`
                  : "";
                const note = String(v.note || "").trim()
                  ? `<div class="proofing-vote-note">"${escapeHtml(v.note)}"</div>`
                  : "";
                return `<div class="proofing-vote-row${isRejected ? " is-rejected" : ""}" data-photo-id="${escapeHtml(pid)}">
                  <button type="button" class="proofing-vote-thumb-btn" data-vote-action="preview" data-photo-id="${escapeHtml(pid)}" title="Click to enlarge preview">
                    ${thumbUrl ? `<img src="${thumbUrl}" alt="${escapeHtml(it.filename || pid)}" loading="lazy" />` : `<span class="proofing-vote-thumb-ph">No preview</span>`}
                  </button>
                  <div class="proofing-vote-info">
                    <div class="proofing-vote-top">
                      ${fav}${stars}<strong class="proofing-vote-name">${escapeHtml(it.filename || pid)}</strong> ${who}
                    </div>
                    ${note}
                  </div>
                  <div class="proofing-vote-actions" role="group" aria-label="Accept or reject vote">
                    <button type="button" class="proofing-vote-dec-btn accept${!isRejected ? " active" : ""}" data-vote-action="accept" data-photo-id="${escapeHtml(pid)}" title="Include this vote in .xmp sync">${escapeHtml(t("proofing.accept", "✓ Accept"))}</button>
                    <button type="button" class="proofing-vote-dec-btn reject${isRejected ? " active" : ""}" data-vote-action="reject" data-photo-id="${escapeHtml(pid)}" title="Exclude this vote from .xmp sync">${escapeHtml(t("proofing.reject", "✕ Reject"))}</button>
                  </div>
                </div>`;
              })
              .join("");

            votesBox.innerHTML = `
              <div class="proofing-votes-header">
                <div class="proofing-votes-summary">${favCnt} &hearts; Favorites &middot; ${ratedCnt} &#9733; Rated &middot; ${noteCnt} Notes &middot; <span class="proofing-votes-accepted-pill">${acceptedCnt}/${voted.length} accepted</span></div>
                <div class="proofing-votes-bulk">
                  <button type="button" class="btn btn-secondary btn-xs" data-vote-action="accept-all">${escapeHtml(t("proofing.acceptAll", "Accept All"))}</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-vote-action="reject-all">${escapeHtml(t("proofing.rejectAll", "Reject All"))}</button>
                </div>
              </div>
              ${previewHtml}
              <div class="proofing-votes-rows">${rows}</div>
            `;
            votesBox.style.display = "block";
            updateSyncButtonLabel();
          };

          if (votesBox) {
            votesBox.addEventListener("click", (ev) => {
              const btn = ev.target?.closest?.("[data-vote-action]");
              if (!btn) return;
              const action = String(btn.getAttribute("data-vote-action") || "");
              const pid = String(btn.getAttribute("data-photo-id") || "");
              if (action === "accept" && pid) {
                voteDecisions.set(pid, "accept");
                renderVotesPanel();
              } else if (action === "reject" && pid) {
                voteDecisions.set(pid, "reject");
                renderVotesPanel();
              } else if (action === "accept-all") {
                for (const it of lastVotedItems) {
                  voteDecisions.set(String(it.photo_id || ""), "accept");
                }
                renderVotesPanel();
              } else if (action === "reject-all") {
                for (const it of lastVotedItems) {
                  voteDecisions.set(String(it.photo_id || ""), "reject");
                }
                renderVotesPanel();
              } else if (action === "preview" && pid) {
                const found = lastVotedItems.find((it) => String(it.photo_id || "") === pid) || null;
                previewItem = previewItem && String(previewItem.photo_id || "") === pid ? null : found;
                renderVotesPanel();
              } else if (action === "close-preview") {
                previewItem = null;
                renderVotesPanel();
              }
            });
          }

          const loadVotes = async () => {
            if (!votesBox) return;
            try {
              const fb = await apiFetch(`/api/proofing/sessions/${encodeURIComponent(token)}/feedback`);
              const items = Array.isArray(fb?.items) ? fb.items : [];
              lastVotedItems = items.filter((it) => {
                const v = it?.vote || {};
                return Boolean(v.favorite || Number(v.rating || 0) > 0 || String(v.note || "").trim());
              });
              for (const it of lastVotedItems) {
                const pid = String(it.photo_id || "");
                if (pid && !voteDecisions.has(pid)) {
                  voteDecisions.set(pid, "accept");
                }
              }
              renderVotesPanel();
            } catch (err) {
              showToast(`Could not load votes: ${err.message}`, "error");
            }
          };
          proofingLanResult.querySelector("#btn-proofing-modal-open")?.addEventListener("click", () => {
            window.open(lanUrl, "_blank", "noopener,noreferrer");
          });
          proofingLanResult.querySelector("#btn-proofing-modal-copy")?.addEventListener("click", async () => {
            try {
              await navigator.clipboard.writeText(lanUrl);
              showToast("LAN Proofing URL copied.", "success");
            } catch {
              showToast(lanUrl, "info");
            }
          });
          proofingLanResult.querySelector("#btn-proofing-modal-votes")?.addEventListener("click", loadVotes);
          btnSyncXmp?.addEventListener("click", async () => {
            try {
              const reqBody = { dry_run: false };
              if (lastVotedItems.length > 0) {
                const acceptedIds = lastVotedItems
                  .map((it) => String(it.photo_id || ""))
                  .filter((pid) => pid && voteDecisions.get(pid) !== "reject");
                if (!acceptedIds.length) {
                  showToast("No accepted votes selected — accept at least one vote before syncing.", "warning");
                  return;
                }
                reqBody.photo_ids = acceptedIds;
              }
              const sRes = await apiFetch(`/api/proofing/sessions/${encodeURIComponent(token)}/sync-xmp`, {
                method: "POST",
                body: reqBody,
              });
              const syncedN = Number(sRes?.synced_count ?? sRes?.updated_count ?? 0);
              if (syncedN > 0) {
                onXmpSynced?.();
              }
              showToast(`Synced ${syncedN} accepted proofing vote(s) to .xmp.`, "success");
            } catch (err) {
              showToast(`Sync failed: ${err.message}`, "error");
            }
          });

          const btnExportOffline = proofingLanResult.querySelector("#btn-proofing-modal-offline");
          btnExportOffline?.addEventListener("click", async () => {
            btnExportOffline.disabled = true;
            try {
              const offRes = await apiFetch(
                `/api/proofing/sessions/${encodeURIComponent(token)}/export-offline`,
                { method: "POST", body: { max_dim: 960 } }
              );
              const savedPath = String(offRes?.path || "").trim();
              const fname = String(offRes?.filename || getFileBasename(savedPath) || "proofing_offline.html");
              showToast(`Offline Proofing HTML saved: ${fname}`, "success");
              if (savedPath) {
                await openExternalPath(savedPath, "folder");
              }
            } catch (err) {
              showToast(`Offline HTML export failed: ${err.message}`, "error");
            } finally {
              btnExportOffline.disabled = false;
            }
          });

          const btnImportJson = proofingLanResult.querySelector("#btn-proofing-modal-import-json");
          const inputImportJson = proofingLanResult.querySelector("#input-proofing-import-json");
          btnImportJson?.addEventListener("click", () => {
            if (inputImportJson) {
              inputImportJson.value = "";
              inputImportJson.click();
            }
          });
          inputImportJson?.addEventListener("change", async () => {
            const file = inputImportJson.files?.[0];
            if (!file) return;
            try {
              const rawText = await file.text();
              const parsed = JSON.parse(rawText);
              const votes = Array.isArray(parsed)
                ? parsed
                : Array.isArray(parsed?.votes)
                  ? parsed.votes
                  : null;
              if (!votes) {
                showToast("Invalid client feedback JSON: expected a 'votes' array.", "error");
                return;
              }
              const impRes = await apiFetch(
                `/api/proofing/sessions/${encodeURIComponent(token)}/import-feedback`,
                {
                  method: "POST",
                  body: {
                    reviewer: typeof parsed?.reviewer === "string" ? parsed.reviewer : null,
                    votes,
                  },
                }
              );
              const impCnt = Number(impRes?.imported_count ?? 0);
              const ignCnt = Number(impRes?.ignored_count ?? 0);
              showToast(
                ignCnt > 0
                  ? `Imported ${impCnt} client vote(s) (${ignCnt} unmatched ignored).`
                  : `Imported ${impCnt} client vote(s).`,
                "success"
              );
              await loadVotes();
            } catch (err) {
              showToast(`Import client JSON failed: ${err.message}`, "error");
            } finally {
              inputImportJson.value = "";
            }
          });

          const btnExportFavs = proofingLanResult.querySelector("#btn-proofing-modal-export-favs");
          btnExportFavs?.addEventListener("click", async () => {
            btnExportFavs.disabled = true;
            try {
              const favRes = await apiFetch(
                `/api/proofing/sessions/${encodeURIComponent(token)}/export-favorites`,
                { method: "POST", body: {} }
              );
              const expCnt = Number(favRes?.exported_count ?? 0);
              const outDir = String(favRes?.output_dir || "").trim();
              showToast(
                `Exported ${expCnt} ♥ favorite photo${expCnt === 1 ? "" : "s"}.`,
                "success"
              );
              if (outDir) {
                await openExternalPath(outDir, "folder");
              }
            } catch (err) {
              showToast(`Export ♥ Favorites failed: ${err.message}`, "error");
            } finally {
              btnExportFavs.disabled = false;
            }
          });
        }
        showToast("LAN Client Proofing session is live — scan the QR code on Wi-Fi!", "success");
        return;
      }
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

    const suggested = String(opts?.defaultTitle || "").trim() || colName || DEFAULT_TITLE;
    if (inputTitle) {
      inputTitle.value = suggested;
    }
    if (inputProofingTitle) {
      inputProofingTitle.value = suggested;
    }

    const reqLayout = opts?.layout || opts?.initialLayout;
    const initialLayout =
      reqLayout === "contact_sheet"
        ? "contact_sheet"
        : reqLayout === "gallery"
          ? "gallery"
          : reqLayout === "client_proofing"
            ? "client_proofing"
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
