/**
 * GlassBox Photo — Recovery Vault, Inspector OCR, Document Dedup & Video Frame Grab UI (extracted from web_ui/app.js in v9.14.29)
 * Zero-Build Vanilla ES Module — Strict CSP compliant.
 */
import { isAudioMeta } from "./compare.js";
import {
  apiFetch,
  copyToClipboard,
  escapeHtml,
  formatBytes,
  getFileBasename,
  showToast,
} from "/static/utils.js";

export function createVaultAndOcrController({
  state,
  el,
  videoExts,
  getLibraryView,
  showConfirmModal,
  findMetaAndSet,
  openSurveyMode,
  renderResults,
  updateSelectionUI,
}) {
  // -- Recovery Vault -------------------------------------------------------

  function syncVaultPayload(data) {
    const items = Array.isArray(data) ? data : (data?.items || []);
    const count = typeof data?.count === "number" ? data.count : items.length;
    const totalBytes = typeof data?.total_bytes === "number"
      ? data.total_bytes
      : items.reduce((sum, it) => sum + (Number(it?.size) || 0), 0);
    return { items, count, totalBytes };
  }

  async function fetchVaultCount() {
    try {
      const data = await apiFetch("/api/vault");
      const { count, totalBytes } = syncVaultPayload(data);
      state.vaultTotalCount = count;
      state.vaultTotalBytes = totalBytes;
      el.badgeVault.textContent = String(count);
    } catch {
      // Ignore
    }
  }

  async function fetchVault() {
    try {
      const data = await apiFetch("/api/vault");
      const { items, count, totalBytes } = syncVaultPayload(data);
      state.vaultItems = items;
      state.vaultTotalCount = count;
      state.vaultTotalBytes = totalBytes;
      const validNames = new Set(items.map((i) => i.vaulted_name || i.name));
      state.selectedVaultNames.forEach((n) => {
        if (!validNames.has(n)) state.selectedVaultNames.delete(n);
      });
      el.badgeVault.textContent = String(count);
      renderVault();
    } catch (err) {
      showToast(`Failed to load vault: ${err.message}`, "error");
    }
  }

  function getFilteredVaultItems() {
    const q = state.vaultQuery.trim().toLowerCase();
    if (!q) return state.vaultItems;
    return state.vaultItems.filter((item) => {
      const orig = String(item.original_path || "").toLowerCase();
      const vname = String(item.vaulted_name || item.name || "").toLowerCase();
      return orig.includes(q) || vname.includes(q);
    });
  }

  function renderVault() {
    if (el.vaultSummaryPill) {
      el.vaultSummaryPill.textContent = `${state.vaultTotalCount.toLocaleString()} file${state.vaultTotalCount === 1 ? "" : "s"} · ${formatBytes(state.vaultTotalBytes)}`;
    }
    const filtered = getFilteredVaultItems();
    el.btnVaultRestore.disabled = state.selectedVaultNames.size === 0;
    el.btnVaultDelete.disabled = state.selectedVaultNames.size === 0;
    if (el.btnVaultEmpty) el.btnVaultEmpty.disabled = state.vaultItems.length === 0;
    if (el.btnVaultSelectAll) el.btnVaultSelectAll.disabled = filtered.length === 0;
    if (el.btnVaultDeselectAll) el.btnVaultDeselectAll.disabled = state.selectedVaultNames.size === 0;

    if (!state.vaultItems.length) {
      el.vaultList.innerHTML = `
        <div class="empty-state">
          <h3>Recovery Vault is Empty</h3>
          <p>Files moved to the Vault can be restored safely at any time.</p>
        </div>
      `;
      return;
    }

    if (!filtered.length) {
      el.vaultList.innerHTML = `
        <div class="empty-state">
          <h3>No Matching Vault Files</h3>
          <p>Try clearing or adjusting your vault filter.</p>
        </div>
      `;
      return;
    }

    el.vaultList.innerHTML = filtered
      .map((item) => {
        const name = item.vaulted_name || item.name;
        const checked = state.selectedVaultNames.has(name);
        const hasThumb = Boolean(item.is_media && item.vault_path);
        const thumbUrl = hasThumb ? `/api/thumbnail?path=${encodeURIComponent(item.vault_path)}&size=96` : "";
        const sizeStr = formatBytes(Number(item.size) || 0);
        return `
          <label class="vault-row">
            <input type="checkbox" class="file-checkbox vault-cb" data-vault-name="${escapeHtml(name)}" ${checked ? "checked" : ""} />
            <div class="vault-thumb-wrap">
              ${hasThumb ? `<img class="vault-thumb" src="${thumbUrl}" loading="lazy" alt="" data-img-fallback="next" />` : ""}
              <span class="vault-thumb-icon ${hasThumb ? "hidden" : ""}" aria-hidden="true">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
              </span>
            </div>
            <div class="file-info">
              <div class="file-top-line">
                <span class="file-name vault-file-path" title="${escapeHtml(item.original_path || name)}">${escapeHtml(item.original_path || name)}</span>
                <span class="pill pill-meta">${escapeHtml(sizeStr)}</span>
              </div>
              <div class="file-dir">Vaulted: ${escapeHtml(item.timestamp || "—")}</div>
            </div>
          </label>
        `;
      })
      .join("");

    el.vaultList.querySelectorAll(".vault-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        const n = cb.dataset.vaultName;
        if (cb.checked) state.selectedVaultNames.add(n);
        else state.selectedVaultNames.delete(n);
        el.btnVaultRestore.disabled = state.selectedVaultNames.size === 0;
        el.btnVaultDelete.disabled = state.selectedVaultNames.size === 0;
        if (el.btnVaultDeselectAll) el.btnVaultDeselectAll.disabled = state.selectedVaultNames.size === 0;
      });
    });
  }

  async function emptyVault() {
    if (!state.vaultItems.length) return;
    const confirmed = await showConfirmModal(
      "Empty Recovery Vault",
      `Permanently delete all ${state.vaultTotalCount.toLocaleString()} file(s) (${formatBytes(state.vaultTotalBytes)}) from the Recovery Vault? This cannot be undone.`,
      "Empty Vault"
    );
    if (!confirmed) return;
    try {
      if (el.btnVaultEmpty) el.btnVaultEmpty.disabled = true;
      const res = await apiFetch("/api/vault/empty", { method: "POST" });
      const deleted = Number(res?.deleted ?? state.vaultTotalCount);
      const freed = Number(res?.freed_bytes ?? state.vaultTotalBytes);
      state.selectedVaultNames.clear();
      await fetchVault();
      showToast(`Emptied vault (${deleted.toLocaleString()} file${deleted === 1 ? "" : "s"} · ${formatBytes(freed)} freed).`, "success");
    } catch (err) {
      showToast(`Failed to empty vault: ${err.message}`, "error");
      await fetchVault();
    }
  }

  // -- Inspector OCR, Document Dedup & Video Frame Grab ---------------------

  function renderInspectorOcrBoxes() {
    const overlay = document.getElementById("inspector-ocr-overlay");
    if (!overlay) return;
    const boxes = Array.isArray(state.inspectorOcrBoxes) ? state.inspectorOcrBoxes : [];
    const show = Boolean(state.inspectorOcrBoxesVisible && boxes.length > 0);
    overlay.classList.toggle("hidden", !show);
    if (!show) {
      overlay.innerHTML = "";
      return;
    }
    const stage = overlay.closest(".sbs-img-stage");
    const img = stage?.querySelector("img.zoomable-img");
    if (stage && img && img.naturalWidth > 0 && img.naturalHeight > 0) {
      const stageRect = stage.getBoundingClientRect();
      const scale = Math.min(stageRect.width / img.naturalWidth, stageRect.height / img.naturalHeight);
      const drawW = img.naturalWidth * scale;
      const drawH = img.naturalHeight * scale;
      const offX = (stageRect.width - drawW) / 2;
      const offY = (stageRect.height - drawH) / 2;
      overlay.style.left = `${offX}px`;
      overlay.style.top = `${offY}px`;
      overlay.style.width = `${drawW}px`;
      overlay.style.height = `${drawH}px`;
    } else {
      overlay.style.left = "0";
      overlay.style.top = "0";
      overlay.style.width = "100%";
      overlay.style.height = "100%";
    }
    overlay.innerHTML = boxes
      .map((b) => {
        const bbox = Array.isArray(b?.bbox) ? b.bbox : null;
        if (!bbox || bbox.length !== 4) return "";
        const [x, y, w, h] = bbox.map(Number);
        if (![x, y, w, h].every(Number.isFinite) || w <= 0 || h <= 0) return "";
        const txt = String(b?.text || "").trim();
        const conf = Number.isFinite(Number(b?.conf)) ? ` (${Math.round(Number(b.conf) * 100)}%)` : "";
        return `<div class="ocr-bbox-rect" style="left:${(x * 100).toFixed(2)}%;top:${(y * 100).toFixed(2)}%;width:${(w * 100).toFixed(2)}%;height:${(h * 100).toFixed(2)}%" title="${escapeHtml(txt + conf)}"></div>`;
      })
      .join("");
  }

  function resetInspectorOcr(hidePanel = false) {
    state.inspectorOcrPath = null;
    state.inspectorOcrText = "";
    state.inspectorOcrBoxes = [];
    state.inspectorOcrBoxesVisible = false;
    if (el.inspectorOcrText) el.inspectorOcrText.textContent = "";
    if (el.inspectorOcrMeta) el.inspectorOcrMeta.textContent = "";
    if (el.btnInspectorOcrCopy) el.btnInspectorOcrCopy.disabled = true;
    if (el.btnInspectorOcrBoxes) {
      el.btnInspectorOcrBoxes.disabled = true;
      el.btnInspectorOcrBoxes.setAttribute("aria-pressed", "false");
      el.btnInspectorOcrBoxes.classList.remove("active");
    }
    if (hidePanel) {
      el.inspectorOcrPanel?.classList.add("hidden");
    }
    renderInspectorOcrBoxes();
  }

  async function runInspectorOcr(path, { force = false, openPanel = true, fromLibrary = false } = {}) {
    const targetPath = path || state.focusedPath || state.compareBPath || state.compareAPath;
    if (!targetPath || state.inspectorOcrBusy) {
      if (!targetPath) showToast("Select a photo first to extract OCR text.", "info");
      return;
    }
    const basename = getFileBasename(targetPath);
    state.inspectorOcrBusy = true;
    if (el.btnInspectorOcr) {
      el.btnInspectorOcr.disabled = true;
      el.btnInspectorOcr.textContent = "Extracting…";
    }
    if (openPanel && !fromLibrary && el.inspectorOcrPanel) {
      el.inspectorOcrPanel.classList.remove("hidden");
      if (el.inspectorOcrMeta) el.inspectorOcrMeta.textContent = "Running offline OCR…";
      if (el.inspectorOcrText) el.inspectorOcrText.textContent = "";
    }
    try {
      const res = await apiFetch("/api/ocr/extract", {
        method: "POST",
        body: { path: targetPath, force: Boolean(force) },
      });
      const text = String(res?.text || "").trim();
      const boxes = Array.isArray(res?.boxes) ? res.boxes : [];
      const wordCount = Number(res?.word_count ?? (text ? text.split(/\s+/).length : 0));
      const engine = String(res?.engine || "ocr");

      if (fromLibrary) {
        if (text) {
          await copyToClipboard(text);
          const snippet = text.length > 90 ? `${text.slice(0, 90)}…` : text;
          showToast(`OCR (${wordCount} words · ${engine}) copied: "${snippet}"`, "success");
        } else {
          showToast(`No text detected in "${basename}" (${engine}).`, "info");
        }
        if (state.workspace === "library") {
          getLibraryView()?.queryItems();
        }
        return;
      }

      state.inspectorOcrPath = targetPath;
      state.inspectorOcrText = text;
      state.inspectorOcrBoxes = boxes;

      if (el.inspectorOcrPanel && openPanel) {
        el.inspectorOcrPanel.classList.remove("hidden");
      }
      if (el.inspectorOcrMeta) {
        el.inspectorOcrMeta.textContent = `${wordCount} word${wordCount === 1 ? "" : "s"} · ${engine}`;
      }
      if (el.inspectorOcrText) {
        el.inspectorOcrText.textContent = text || "No text detected in this photo.";
      }
      if (el.btnInspectorOcrCopy) {
        el.btnInspectorOcrCopy.disabled = !text;
      }
      if (el.btnInspectorOcrBoxes) {
        el.btnInspectorOcrBoxes.disabled = boxes.length === 0;
      }
      renderInspectorOcrBoxes();
    } catch (err) {
      if (el.inspectorOcrMeta && !fromLibrary) el.inspectorOcrMeta.textContent = "OCR failed";
      showToast(`OCR extraction failed: ${err.message}`, "error");
    } finally {
      state.inspectorOcrBusy = false;
      if (el.btnInspectorOcr) {
        el.btnInspectorOcr.disabled = false;
        el.btnInspectorOcr.textContent = "Extract OCR";
      }
    }
  }

  function closeDocumentDedupModal() {
    el.ocrDocModal?.classList.add("hidden");
  }

  async function openDocumentDedupModal() {
    if (!el.ocrDocModal || !el.ocrDocModalBody) return;
    const libraryView = getLibraryView();
    const paths = [];
    const seen = new Set();
    const pushImg = (p, meta) => {
      if (!p || seen.has(p)) return;
      const ext = (String(meta?.name || p).split(".").pop() || "").toUpperCase();
      if (isAudioMeta(meta) || typeof meta?.duration === "number" || videoExts.has(ext)) return;
      seen.add(p);
      paths.push(p);
    };

    if (state.workspace === "library" && libraryView) {
      const libPaths = libraryView.selectedPaths.size > 0
        ? [...libraryView.selectedPaths]
        : libraryView.items.filter((it) => it?.path && !it.is_offline).map((it) => it.path);
      for (const p of libPaths) pushImg(p, null);
    } else if (state.selectedPaths.size >= 2) {
      for (const p of state.selectedPaths) pushImg(p, findMetaAndSet(p)?.meta);
    } else {
      for (const s of state.sets) {
        for (const m of s.metas || []) pushImg(m.path, m);
      }
    }

    if (paths.length < 2) {
      showToast("Need at least 2 photos in the active scan or Library to detect duplicate documents.", "info");
      return;
    }

    el.ocrDocModal.classList.remove("hidden");
    if (el.ocrDocSummaryPill) el.ocrDocSummaryPill.textContent = "Scanning…";
    el.ocrDocModalBody.innerHTML = `<div class="empty-state compact"><p>Comparing OCR text across ${paths.length.toLocaleString()} photo(s)&hellip;</p></div>`;

    try {
      const res = await apiFetch("/api/ocr/document-dups", {
        method: "POST",
        body: { paths, min_jaccard: 0.55 },
      });
      const sets = Array.isArray(res?.sets) ? res.sets : [];
      const scanned = Number(res?.scanned ?? paths.length);
      if (el.ocrDocSummaryPill) {
        el.ocrDocSummaryPill.textContent = `${sets.length} group${sets.length === 1 ? "" : "s"} · ${scanned} scanned`;
      }
      if (!sets.length) {
        el.ocrDocModalBody.innerHTML = `
          <div class="empty-state compact">
            <h3>No Duplicate Documents Found</h3>
            <p>Scanned ${scanned.toLocaleString()} photo(s). Tip: run <strong>Scan OCR</strong> in Library or extract OCR on document photos first.</p>
          </div>
        `;
        return;
      }

      el.ocrDocModalBody.innerHTML = sets
        .map((grp, idx) => {
          const gPaths = Array.isArray(grp.paths) ? grp.paths : [];
          const scores = Array.isArray(grp.similarity_scores) ? grp.similarity_scores : [];
          const terms = Array.isArray(grp.shared_terms) ? grp.shared_terms.slice(0, 8) : [];
          const avgSim = scores.length
            ? Math.round((scores.reduce((a, b) => a + Number(b || 0), 0) / scores.length) * 100)
            : 0;
          const thumbsHtml = gPaths
            .map((p, ti) => {
              const tileUrl = `/api/survey/tile?path=${encodeURIComponent(p)}&size=240`;
              const name = getFileBasename(p);
              const scoreBadge =
                typeof scores[ti] === "number" ? `<span class="pill pill-sim">${Math.round(scores[ti] * 100)}%</span>` : "";
              return `
                <div class="ocr-doc-thumb-card" title="${escapeHtml(p)}">
                  <div class="ocr-doc-thumb-wrap">
                    <img class="ocr-doc-thumb-img" src="${escapeHtml(tileUrl)}" loading="lazy" alt="${escapeHtml(name)}" data-img-fallback="hide" />
                  </div>
                  <div class="ocr-doc-thumb-foot">
                    <span class="ocr-doc-thumb-name">${escapeHtml(name)}</span>
                    ${scoreBadge}
                  </div>
                </div>
              `;
            })
            .join("");
          const termsHtml = terms.length
            ? `<div class="ocr-doc-terms">${terms.map((t) => `<span class="pill pill-meta">${escapeHtml(t)}</span>`).join("")}</div>`
            : "";
          return `
            <div class="ocr-doc-group" data-doc-group-idx="${idx}">
              <div class="ocr-doc-group-head">
                <div class="ocr-doc-group-title">
                  <strong>Document Group ${idx + 1}</strong>
                  <span class="pill pill-meta">${gPaths.length} docs</span>
                  ${avgSim > 0 ? `<span class="pill pill-sim">${avgSim}% text match</span>` : ""}
                </div>
                <div class="ocr-doc-group-actions">
                  <button type="button" class="btn btn-primary btn-xs" data-ocr-doc-survey="${idx}">Open in Survey</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-ocr-doc-select="${idx}" ${gPaths.length < 2 ? "disabled" : ""}>Select Dupes</button>
                </div>
              </div>
              ${termsHtml}
              <div class="ocr-doc-thumbs">${thumbsHtml}</div>
            </div>
          `;
        })
        .join("");

      el.ocrDocModalBody.querySelectorAll("[data-ocr-doc-survey]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const g = sets[Number(btn.dataset.ocrDocSurvey)];
          if (g?.paths?.length) {
            closeDocumentDedupModal();
            openSurveyMode(g.paths, `Document Group (${g.paths.length} docs)`);
          }
        });
      });

      el.ocrDocModalBody.querySelectorAll("[data-ocr-doc-select]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const g = sets[Number(btn.dataset.ocrDocSelect)];
          if (!g?.paths || g.paths.length < 2) return;
          let selected = 0;
          const lv = getLibraryView();
          for (const p of g.paths.slice(1)) {
            const found = findMetaAndSet(p);
            if (found?.meta?.is_protected) continue;
            if (state.workspace === "library" && lv) {
              lv.selectedPaths.add(p);
            } else {
              state.selectedPaths.add(p);
            }
            selected++;
          }
          if (state.workspace === "library" && lv) {
            lv.renderGrid();
            lv.renderStatusBar();
          } else {
            renderResults();
            updateSelectionUI();
          }
          showToast(`Selected ${selected} duplicate document(s) (kept first copy).`, "success");
        });
      });
    } catch (err) {
      if (el.ocrDocSummaryPill) el.ocrDocSummaryPill.textContent = "Error";
      el.ocrDocModalBody.innerHTML = `<div class="empty-state compact"><h3>Document Dedup Failed</h3><p>${escapeHtml(err.message)}</p></div>`;
      showToast(`Document deduplication failed: ${err.message}`, "error");
    }
  }

  function formatVideoTsLabel(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${String(r).padStart(2, "0")}`;
  }

  async function grabVideoFrame(path, timestampSec, btnEl = null) {
    if (!path) return;
    const ts = Math.max(0, Number(timestampSec) || 0);
    const prevText = btnEl ? btnEl.textContent : "";
    if (btnEl) {
      btnEl.disabled = true;
      btnEl.textContent = "Saving…";
    }
    try {
      const res = await apiFetch("/api/video/grab-frame", {
        method: "POST",
        body: { path, timestamp_sec: ts },
      });
      const fname = res?.filename || getFileBasename(res?.saved_path || "frame.jpg");
      const tsLbl = formatVideoTsLabel(res?.timestamp_sec ?? ts);
      showToast(`Saved frame: ${fname} @ ${tsLbl}`, "success");
    } catch (err) {
      showToast(`Frame grab failed: ${err.message}`, "error");
    } finally {
      if (btnEl) {
        btnEl.disabled = false;
        btnEl.textContent = prevText || "Save Frame as JPG";
      }
    }
  }

  function closeLibraryVideoModal() {
    if (el.libVideoPlayer) {
      el.libVideoPlayer.pause();
      el.libVideoPlayer.removeAttribute("src");
      el.libVideoPlayer.load();
    }
    state.libVideoPath = null;
    el.libVideoModal?.classList.add("hidden");
  }

  function openLibraryVideoModal(item) {
    if (!el.libVideoModal || !el.libVideoPlayer || !item?.path) return;
    const path = String(item.path);
    const name = item.name || getFileBasename(path);
    const startSec =
      typeof item.matched_timestamp_sec === "number" && Number.isFinite(item.matched_timestamp_sec)
        ? Math.max(0, item.matched_timestamp_sec)
        : 0;
    state.libVideoPath = path;
    if (el.libVideoModalTitle) el.libVideoModalTitle.textContent = name;
    if (el.libVideoTsPill) el.libVideoTsPill.textContent = formatVideoTsLabel(startSec);
    el.libVideoModal.classList.remove("hidden");

    const mediaUrl = `/api/media?path=${encodeURIComponent(path)}`;
    el.libVideoPlayer.src = mediaUrl;
    const onMeta = () => {
      if (startSec > 0 && Number.isFinite(el.libVideoPlayer.duration)) {
        el.libVideoPlayer.currentTime = Math.min(startSec, Math.max(0, el.libVideoPlayer.duration - 0.1));
      }
      el.libVideoPlayer.play().catch(() => {});
    };
    el.libVideoPlayer.addEventListener("loadedmetadata", onMeta, { once: true });
  }

  return {
    syncVaultPayload,
    fetchVaultCount,
    fetchVault,
    getFilteredVaultItems,
    renderVault,
    emptyVault,
    renderInspectorOcrBoxes,
    resetInspectorOcr,
    runInspectorOcr,
    closeDocumentDedupModal,
    openDocumentDedupModal,
    formatVideoTsLabel,
    grabVideoFrame,
    closeLibraryVideoModal,
    openLibraryVideoModal,
  };
}
