/**
 * DupFinder Pro — AI Model Manager & Personal Taste Controller (Zero-Build ES Module)
 *
 * Manages:
 *  - On-Demand AI Model Manager Modal (#models-modal):
 *    3-tab switcher ("onnx" | "vlm" | "engines"), ONNX model catalog
 *    download/remove, Offline OCR engine selector + 1-click RapidOCR install,
 *    and Semantic Search encoder selector (CLIP / SigLIP 2).
 *  - Personal Taste ("Cull like Me") — Settings → AI controller:
 *    status rendering, local model training, and reset.
 *
 * Strict CSP compliant: zero inline event handlers, zero window.alert/confirm/prompt.
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  showToast as defaultShowToast,
} from "./utils.js";

/**
 * Create the AI Model Manager & Personal Taste controller.
 *
 * @param {object} deps
 * @param {object} deps.el - Shared DOM element map from app.js
 * @param {object} deps.state - Shared application state from app.js
 * @param {Function} [deps.apiFetch] - JSON API fetch helper (defaults to utils.apiFetch)
 * @param {Function} [deps.showToast] - Toast notification helper (defaults to utils.showToast)
 * @param {Function} [deps.escapeHtml] - HTML escaping helper (defaults to utils.escapeHtml)
 * @param {Function} deps.showConfirmModal - Async confirmation modal (title, message, confirmLabel) => Promise<boolean>
 * @param {Function} [deps.fetchAiModels] - Refreshes Settings → AI model selector after download/delete
 * @param {Function} [deps.updateFaceCullingStatusUI] - Syncs face-culling readiness badge
 * @param {Function} [deps.onVlmTabActivated] - Called when the "vlm" tab is activated or refreshed (e.g. vlmController.loadSettingsPanel)
 * @param {Function} [deps.onTasteChanged] - Async callback to refresh Library or Scan results after training/resetting Personal Taste
 * @param {Function} [deps.closeOtherOverlays] - Closes competing popovers/modals when opening #models-modal
 * @param {Function} [deps.closeSettingsPopover] - Closes Settings popover when opening Model Manager from Settings
 */
export function createModelManagerController({
  el,
  state,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  escapeHtml = defaultEscapeHtml,
  showConfirmModal,
  fetchAiModels = null,
  updateFaceCullingStatusUI = null,
  onVlmTabActivated = null,
  onTasteChanged = null,
  closeOtherOverlays = null,
  closeSettingsPopover = null,
}) {
  // ============================================================================
  // Personal Taste ("Cull like Me") — Settings → AI Controller
  // ============================================================================
  let _tasteBusy = false;

  function renderTasteStatusUI(status) {
    const trained = Boolean(status?.trained);
    if (el.tasteStatusPill) {
      if (trained) {
        const accPct = Math.round(Number(status?.cv_accuracy || 0) * 100);
        el.tasteStatusPill.textContent = accPct > 0 ? `Trained · ${accPct}% CV` : "Trained";
        el.tasteStatusPill.className = "selection-pill has-selection";
      } else {
        el.tasteStatusPill.textContent = "Not trained";
        el.tasteStatusPill.className = "selection-pill";
      }
    }
    if (el.btnTasteReset) {
      el.btnTasteReset.disabled = _tasteBusy || !trained;
    }
    if (el.btnTasteTrain) {
      el.btnTasteTrain.disabled = _tasteBusy;
      el.btnTasteTrain.textContent = _tasteBusy ? "Training…" : "Train Taste Model";
    }
    if (el.tasteDetailsBox) {
      if (!trained) {
        el.tasteDetailsBox.classList.add("hidden");
        el.tasteDetailsBox.innerHTML = "";
      } else {
        const sampleCount = Number(status?.sample_count ?? 0);
        const posCount = Number(status?.pos_count ?? 0);
        const negCount = Number(status?.neg_count ?? 0);
        const cvPct = (Number(status?.cv_accuracy || 0) * 100).toFixed(1);
        const modelId = String(status?.model_id || "clip");
        const traits = Array.isArray(status?.top_traits) ? status.top_traits.filter(Boolean).slice(0, 6) : [];
        const traitsHtml = traits.length
          ? `<div class="taste-traits-row">${traits.map((t) => `<span class="taste-trait-pill">${escapeHtml(t)}</span>`).join("")}</div>`
          : "";
        el.tasteDetailsBox.classList.remove("hidden");
        el.tasteDetailsBox.innerHTML = `
          <div class="taste-metrics-row">
            <span><strong>${sampleCount.toLocaleString()}</strong> samples (+${posCount} / &minus;${negCount})</span>
            <span>5-Fold CV: <strong>${escapeHtml(cvPct)}%</strong></span>
            <span>Model: <code>${escapeHtml(modelId)}</code></span>
          </div>
          ${traitsHtml}
        `;
      }
    }
  }

  async function loadTasteStatus() {
    try {
      const data = await apiFetch("/api/taste/status");
      renderTasteStatusUI(data);
    } catch {
      // Silent if endpoint unavailable
    }
  }

  async function trainPersonalTaste() {
    if (_tasteBusy) return;
    _tasteBusy = true;
    renderTasteStatusUI({ trained: false });
    showToast("Training Personal Taste model locally from your picks & ratings…", "info");
    try {
      const useBg = Boolean(el.chkTasteBgFallback ? el.chkTasteBgFallback.checked : true);
      const res = await apiFetch("/api/taste/train", {
        method: "POST",
        body: { album_ids: [], use_unrated_background: useBg },
      });
      renderTasteStatusUI(res);
      const scored = Number(res?.scored_count ?? 0);
      const accPct = Math.round(Number(res?.cv_accuracy || 0) * 100);
      showToast(
        `Personal Taste trained (${accPct}% CV accuracy) — scored ${scored.toLocaleString()} photo(s).`,
        "success"
      );
      if (typeof onTasteChanged === "function") {
        await onTasteChanged();
      }
    } catch (err) {
      showToast(`Personal Taste training failed: ${err.message}`, "error");
      await loadTasteStatus();
    } finally {
      _tasteBusy = false;
      if (el.btnTasteTrain) {
        el.btnTasteTrain.disabled = false;
        el.btnTasteTrain.textContent = "Train Taste Model";
      }
    }
  }

  async function resetPersonalTaste() {
    if (_tasteBusy) return;
    _tasteBusy = true;
    if (el.btnTasteReset) el.btnTasteReset.disabled = true;
    try {
      await apiFetch("/api/taste/model", { method: "DELETE" });
      renderTasteStatusUI({ trained: false });
      showToast("Personal Taste model reset.", "info");
      if (typeof onTasteChanged === "function") {
        await onTasteChanged();
      }
    } catch (err) {
      showToast(`Failed to reset Personal Taste model: ${err.message}`, "error");
    } finally {
      _tasteBusy = false;
      await loadTasteStatus();
    }
  }

  // ============================================================================
  // On-Demand AI Model Manager Modal (#models-modal)
  // ============================================================================
  let modelCatalogRequestSeq = 0;

  function resolveModelCategoryBadge(rawCategory) {
    const cat = String(rawCategory || "").trim().toLowerCase();
    if (cat.includes("face") || cat.includes("eye") || cat.includes("blink")) {
      return { label: "Face AI", cls: "model-cat-face" };
    }
    if (cat.includes("multi")) {
      return { label: "Multilingual", cls: "model-cat-multilingual" };
    }
    if (cat.includes("text") || cat.includes("keyword") || cat.includes("search")) {
      return { label: "Text Search", cls: "model-cat-text" };
    }
    return { label: "Vision", cls: "model-cat-vision" };
  }

  function formatModelLanguages(langs) {
    if (Array.isArray(langs) && langs.length) {
      return langs.map((l) => String(l).trim()).filter(Boolean).join(" + ");
    }
    if (typeof langs === "string" && langs.trim()) {
      return langs.trim();
    }
    return "";
  }

  function formatModelSizeMb(model) {
    if (typeof model?.size_mb === "number" && Number.isFinite(model.size_mb) && model.size_mb > 0) {
      return `${model.size_mb >= 100 ? Math.round(model.size_mb) : model.size_mb.toFixed(1)} MB`;
    }
    if (typeof model?.size_label === "string" && model.size_label.trim()) {
      return model.size_label.trim();
    }
    return "";
  }

  function renderModelCatalog() {
    if (!el.modelsCatalogList) return;
    const items = Array.isArray(state.modelCatalog) ? state.modelCatalog : [];

    if (el.modelsSummaryPill) {
      const installedCount = items.filter((m) => Boolean(m?.installed)).length;
      el.modelsSummaryPill.textContent = `${installedCount} / ${items.length} installed`;
    }

    if (!items.length) {
      const emptyDiv = document.createElement("div");
      emptyDiv.className = "models-catalog-status";
      emptyDiv.textContent = "No AI models found in catalog.";
      el.modelsCatalogList.replaceChildren(emptyDiv);
      return;
    }

    const frag = document.createDocumentFragment();
    for (const model of items) {
      const modelId = String(model?.id || model?.model_id || model?.name || "");
      const displayName = String(model?.label || model?.display_name || model?.name || modelId || "AI Model");
      const isInstalled = Boolean(model?.installed);
      const isCore = Boolean(model?.core ?? model?.is_core);
      const isDownloadable = Boolean(model?.downloadable);
      const statusStr = String(model?.status || "").trim().toLowerCase();
      const isPlanned = statusStr === "planned" || (!isInstalled && !isDownloadable);
      const isBusy = state.modelCatalogBusyIds.has(modelId);

      const row = document.createElement("div");
      row.className = `model-catalog-row${isPlanned ? " is-planned" : ""}`;
      row.setAttribute("role", "listitem");

      const main = document.createElement("div");
      main.className = "model-row-main";

      const header = document.createElement("div");
      header.className = "model-row-header";

      const nameEl = document.createElement("span");
      nameEl.className = "model-row-name";
      nameEl.textContent = displayName;
      header.appendChild(nameEl);

      const catInfo = resolveModelCategoryBadge(model?.category ?? model?.kind);
      const catBadge = document.createElement("span");
      catBadge.className = `model-cat-badge ${catInfo.cls}`;
      catBadge.textContent = catInfo.label;
      header.appendChild(catBadge);

      main.appendChild(header);

      const metaBits = [];
      const langText = formatModelLanguages(model?.languages ?? model?.language);
      if (langText) metaBits.push(langText);
      const sizeText = formatModelSizeMb(model);
      if (sizeText) metaBits.push(sizeText);
      if (typeof model?.license === "string" && model.license.trim()) {
        metaBits.push(model.license.trim());
      }
      if (isCore) {
        metaBits.push("Bundled Core");
      }

      if (metaBits.length) {
        const metaEl = document.createElement("div");
        metaEl.className = "model-row-meta";
        metaBits.forEach((bit, idx) => {
          if (idx > 0) {
            const sep = document.createElement("span");
            sep.className = "model-meta-sep";
            sep.textContent = "·";
            metaEl.appendChild(sep);
          }
          const span = document.createElement("span");
          span.textContent = bit;
          metaEl.appendChild(span);
        });
        main.appendChild(metaEl);
      }

      const noteText = isPlanned
        ? String(model?.note || model?.description || "Plug-in slot prepared for native Multilingual CLIP / SigLIP2")
        : String(model?.description || "");
      if (noteText) {
        const noteEl = document.createElement("div");
        noteEl.className = "model-row-note";
        noteEl.textContent = noteText;
        main.appendChild(noteEl);
      }

      const actions = document.createElement("div");
      actions.className = "model-row-actions";

      if (isInstalled) {
        const badge = document.createElement("span");
        badge.className = "model-status-badge model-status-installed";
        badge.textContent = "Installed";
        actions.appendChild(badge);

        if (!isCore && model?.removable !== false) {
          const rmBtn = document.createElement("button");
          rmBtn.type = "button";
          rmBtn.className = "btn btn-danger-soft btn-xs";
          rmBtn.textContent = isBusy ? "Removing…" : "Remove";
          rmBtn.disabled = isBusy;
          rmBtn.addEventListener("click", () => confirmAndDeleteModel(model));
          actions.appendChild(rmBtn);
        }
      } else if (isDownloadable && !isPlanned) {
        const dlBtn = document.createElement("button");
        dlBtn.type = "button";
        dlBtn.className = "btn btn-primary btn-xs";
        dlBtn.textContent = isBusy ? "Downloading…" : "Download";
        dlBtn.disabled = isBusy;
        dlBtn.addEventListener("click", () => downloadCatalogModel(model));
        actions.appendChild(dlBtn);
      } else {
        const plannedBadge = document.createElement("span");
        plannedBadge.className = "model-status-badge model-status-planned";
        plannedBadge.textContent = "v8.x Ready";
        actions.appendChild(plannedBadge);
      }

      row.appendChild(main);
      row.appendChild(actions);
      frag.appendChild(row);
    }

    el.modelsCatalogList.replaceChildren(frag);
  }

  function renderOcrEngineCard(ocrInfo) {
    if (!el.modelsOcrCard || !ocrInfo) return;
    const pref = String(ocrInfo.preferred || "auto");
    const active = String(ocrInfo.engine || "none");
    const rapidInstalled = Boolean(ocrInfo.rapidocr_installed);
    const canInstallRapid = Boolean(ocrInfo.can_install_rapidocr);
    const winAvail = Boolean(ocrInfo.windows_ocr_available);
    const installing = Boolean(ocrInfo.installing_rapidocr || state.ocrInstallingRapid);

    if (el.modelsOcrBadge) {
      const activeLabel = installing
        ? "Installing RapidOCR…"
        : active === "rapidocr"
          ? "Active: RapidOCR (ONNX)"
          : active === "windows_ocr"
            ? "Active: Windows OCR"
            : "Unavailable";
      el.modelsOcrBadge.textContent = activeLabel;
      el.modelsOcrBadge.className = `model-status-badge ${active !== "none" ? "model-status-installed" : "model-status-planned"}`;
    }
    if (el.modelsOcrDesc) {
      if (installing) {
        el.modelsOcrDesc.textContent = "Downloading & installing RapidOCR (PaddleOCR ONNX) in the background…";
      } else if (rapidInstalled) {
        el.modelsOcrDesc.textContent = "Both Windows OCR (built-in) and RapidOCR (PaddleOCR ONNX) are ready offline.";
      } else if (canInstallRapid) {
        el.modelsOcrDesc.textContent = "Windows 10/11 Offline OCR is ready (0 MB). Click 'Install RapidOCR' for 1-click PaddleOCR ONNX setup — no terminal needed.";
      } else {
        el.modelsOcrDesc.textContent = "Windows 10/11 Offline OCR is built in and ready (0 MB). Add more languages via Windows Languages.";
      }
    }
    if (el.btnModelsOcrInstall) {
      el.btnModelsOcrInstall.classList.toggle("hidden", rapidInstalled || !canInstallRapid);
      el.btnModelsOcrInstall.disabled = installing;
      el.btnModelsOcrInstall.textContent = installing ? "Installing…" : "Install RapidOCR";
    }
    if (el.btnModelsOcrWinLangs) {
      el.btnModelsOcrWinLangs.classList.toggle("hidden", !winAvail);
    }
    el.modelsOcrSelector?.querySelectorAll("[data-ocr-engine]").forEach((btn) => {
      const val = btn.dataset.ocrEngine;
      btn.classList.toggle("active", val === pref);
      if (val === "rapidocr") {
        btn.disabled = !rapidInstalled || installing;
        btn.title = rapidInstalled
          ? "Use RapidOCR (PaddleOCR ONNX Runtime)"
          : canInstallRapid
            ? "Click 'Install RapidOCR' to set up automatically with 1 click"
            : "Available in Python source mode";
      } else if (val === "windows_ocr") {
        btn.disabled = !winAvail || installing;
        btn.title = winAvail ? "Use built-in Windows 10/11 Offline OCR (0 MB)" : "Windows 10/11 only";
      } else {
        btn.disabled = installing;
        btn.title = "Automatically use RapidOCR if installed, otherwise Windows OCR";
      }
    });
  }

  async function installRapidOcrOneClick() {
    if (state.ocrInstallingRapid) return;
    const confirmed = await showConfirmModal(
      "Install RapidOCR (ONNX)",
      "Download and install RapidOCR (PaddleOCR ONNX) automatically in the background? No terminal required — once finished, RapidOCR will activate immediately.",
      "Install Now"
    );
    if (!confirmed) return;

    state.ocrInstallingRapid = true;
    renderOcrEngineCard({ ...(state.ocrBackendInfo || {}), installing_rapidocr: true });
    showToast("Installing RapidOCR (ONNX) in background… this may take 20–60 seconds.", "info");

    try {
      await apiFetch("/api/ocr/install-rapidocr", { method: "POST" });
      const poll = async () => {
        try {
          const st = await apiFetch("/api/ocr/status");
          state.ocrBackendInfo = st;
          if (st.installing_rapidocr) {
            renderOcrEngineCard(st);
            setTimeout(poll, 1800);
            return;
          }
          state.ocrInstallingRapid = false;
          renderOcrEngineCard(st);
          if (st.install_error) {
            showToast(`RapidOCR install failed: ${st.install_error}`, "error");
          } else if (st.rapidocr_installed) {
            if (state.capabilities) state.capabilities.ocr_backend = st.engine;
            showToast("RapidOCR (ONNX) installed and activated!", "success");
          }
        } catch (err) {
          state.ocrInstallingRapid = false;
          showToast(`Install status check failed: ${err.message}`, "error");
        }
      };
      setTimeout(poll, 1800);
    } catch (err) {
      state.ocrInstallingRapid = false;
      renderOcrEngineCard(state.ocrBackendInfo || {});
      showToast(`Could not start RapidOCR install: ${err.message}`, "error");
    }
  }

  async function selectOcrEnginePreference(engine) {
    try {
      const res = await apiFetch("/api/ocr/engine", {
        method: "POST",
        body: { engine },
      });
      state.ocrBackendInfo = res;
      if (state.capabilities) {
        state.capabilities.ocr_backend = res.engine;
      }
      renderOcrEngineCard(res);
      const lbl =
        engine === "rapidocr"
          ? "RapidOCR (ONNX)"
          : engine === "windows_ocr"
            ? "Windows OCR"
            : `Auto (${res.engine === "rapidocr" ? "RapidOCR" : "Windows OCR"})`;
      showToast(`Offline OCR engine set to ${lbl}.`, "success");
    } catch (err) {
      showToast(`Could not switch OCR engine: ${err.message}`, "error");
    }
  }

  function renderSemanticEncoderCard(semanticInfo) {
    if (!el.modelsSemanticCard || !semanticInfo) return;
    const preferred = String(semanticInfo.preferred || "auto").toLowerCase();
    const active = String(semanticInfo.active || "none").toLowerCase();
    const clipReady = Boolean(semanticInfo.clip_ready);
    const siglip2Ready = Boolean(semanticInfo.siglip2_ready);
    const dim = Number(semanticInfo.active_dim || (active === "siglip2" ? 768 : 512));

    if (el.modelsSemanticBadge) {
      let badgeText = "No Semantic Model Installed";
      if (active === "siglip2") {
        badgeText = `Active: SigLIP 2 Multilingual (${dim}-D)`;
      } else if (active === "clip") {
        badgeText = `Active: CLIP ViT-B/32 (${dim}-D)`;
      }
      el.modelsSemanticBadge.textContent = badgeText;
      el.modelsSemanticBadge.className = `model-status-badge ${active !== "none" ? "model-status-installed" : "model-status-optional"}`;
    }

    el.modelsSemanticSelector?.querySelectorAll("[data-semantic-encoder]").forEach((btn) => {
      const enc = btn.dataset.semanticEncoder;
      const isActive = enc === preferred;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-pressed", String(isActive));
      if (enc === "siglip2") {
        btn.disabled = !siglip2Ready;
        btn.title = siglip2Ready
          ? "Use SigLIP 2 Base Multilingual (768-D, native DE/EN)"
          : "Download 'SigLIP 2 Base Multilingual' below to enable";
      } else if (enc === "clip") {
        btn.disabled = !clipReady;
        btn.title = clipReady
          ? "Use OpenCLIP ViT-B/32 (512-D)"
          : "Download CLIP ViT-B/32 below to enable";
      } else {
        btn.disabled = false;
      }
    });
  }

  async function selectSemanticEncoderPreference(encoder) {
    try {
      const res = await apiFetch("/api/models/semantic-encoder", {
        method: "POST",
        body: { encoder },
      });
      renderSemanticEncoderCard(res);
      const activeLbl =
        res?.active === "siglip2"
          ? "SigLIP 2 Multilingual (768-D)"
          : res?.active === "clip"
            ? "CLIP ViT-B/32 (512-D)"
            : "None";
      showToast(`Semantic search engine set to ${encoder === "auto" ? `Auto (${activeLbl})` : activeLbl}.`, "success");
    } catch (err) {
      showToast(`Could not switch semantic engine: ${err.message}`, "error");
    }
  }

  function ensureGpuHintBanner() {
    if (!el.modelsCatalogList) return null;
    const existing = document.getElementById("models-gpu-hint-banner");
    if (existing) return existing;
    const parent = el.modelsCatalogList.parentElement;
    if (!parent) return null;
    const banner = document.createElement("div");
    banner.id = "models-gpu-hint-banner";
    banner.className = "models-gpu-hint-banner hidden";
    banner.setAttribute("role", "status");
    banner.style.display = "flex";
    banner.style.alignItems = "center";
    banner.style.gap = "8px";
    banner.style.padding = "8px 12px";
    banner.style.marginBottom = "10px";
    banner.style.borderRadius = "8px";
    banner.style.fontSize = "12px";
    banner.style.lineHeight = "1.4";
    banner.style.background = "var(--bg-elevated, rgba(255,255,255,0.04))";
    banner.style.border = "1px solid var(--border-subtle, rgba(255,255,255,0.1))";
    banner.style.color = "var(--text-secondary, inherit)";
    parent.insertBefore(banner, el.modelsCatalogList);
    return banner;
  }

  function resolveGpuProviderLabel(providers) {
    const list = Array.isArray(providers) ? providers.map((p) => String(p || "")) : [];
    if (list.some((p) => /dml/i.test(p))) return "DirectML GPU";
    if (list.some((p) => /cuda/i.test(p))) return "CUDA GPU";
    if (list.some((p) => /tensorrt/i.test(p))) return "TensorRT GPU";
    if (list.some((p) => /coreml/i.test(p))) return "CoreML GPU";
    if (list.some((p) => /rocm/i.test(p))) return "ROCm GPU";
    return "GPU Accelerated";
  }

  function renderGpuHintBanner(gpuInfo = state.gpuInfo) {
    const banner = ensureGpuHintBanner();
    if (!banner) return;
    if (!gpuInfo || typeof gpuInfo !== "object") {
      banner.classList.add("hidden");
      banner.style.display = "none";
      banner.innerHTML = "";
      return;
    }

    const hasGpu = Boolean(gpuInfo.has_gpu_provider);
    const providers = Array.isArray(gpuInfo.providers) ? gpuInfo.providers : [];
    const hint = typeof gpuInfo.gpu_hint === "string" ? gpuInfo.gpu_hint.trim() : "";

    if (hasGpu) {
      const gpuLabel = resolveGpuProviderLabel(providers);
      const shortProviders = providers
        .map((p) => String(p || "").replace(/ExecutionProvider$/i, ""))
        .filter(Boolean);
      const providerDetail = shortProviders.length ? `ONNX Runtime providers: ${shortProviders.join(", ")}` : "Hardware acceleration active";
      banner.innerHTML = `
        <span class="compute-badge compute-badge-gpu">${escapeHtml(gpuLabel)}</span>
        <span class="models-gpu-hint-text">${escapeHtml(providerDetail)}</span>
      `;
      banner.classList.remove("hidden");
      banner.style.display = "flex";
      return;
    }

    if (hint) {
      banner.innerHTML = `
        <span class="compute-badge compute-badge-cpu">CPU</span>
        <span class="models-gpu-hint-text">${escapeHtml(hint)}</span>
      `;
      banner.classList.remove("hidden");
      banner.style.display = "flex";
      return;
    }

    banner.classList.add("hidden");
    banner.style.display = "none";
    banner.innerHTML = "";
  }

  async function loadModelCatalog() {
    if (!el.modelsCatalogList) return;
    const reqId = ++modelCatalogRequestSeq;
    if (el.btnModelsRefresh) el.btnModelsRefresh.disabled = true;
    if (!state.modelCatalog.length) {
      const loadingEl = document.createElement("div");
      loadingEl.className = "models-catalog-status";
      loadingEl.textContent = "Loading model catalog…";
      el.modelsCatalogList.replaceChildren(loadingEl);
      if (el.modelsSummaryPill) el.modelsSummaryPill.textContent = "Loading…";
    }
    if (state.gpuInfo) {
      renderGpuHintBanner(state.gpuInfo);
    }

    try {
      const [catalogRes, modelsRes] = await Promise.allSettled([
        apiFetch("/api/models/catalog"),
        apiFetch("/api/models"),
      ]);
      if (reqId !== modelCatalogRequestSeq) return;
      if (catalogRes.status !== "fulfilled") {
        throw catalogRes.reason;
      }
      const data = catalogRes.value;
      const modelsData = modelsRes.status === "fulfilled" ? modelsRes.value : null;
      const resolvedGpuInfo = modelsData?.gpu_info || data?.gpu_info || state.gpuInfo || null;
      if (resolvedGpuInfo) {
        state.gpuInfo = resolvedGpuInfo;
      }
      renderGpuHintBanner(state.gpuInfo);
      if (data?.ocr) {
        state.ocrBackendInfo = data.ocr;
        renderOcrEngineCard(data.ocr);
      }
      if (data?.semantic) {
        renderSemanticEncoderCard(data.semantic);
      }
      const list = Array.isArray(data)
        ? data
        : (Array.isArray(data?.models) ? data.models : (Array.isArray(data?.catalog) ? data.catalog : []));
      state.modelCatalog = list;
      const faceModel = list.find(
        (m) =>
          String(m?.id || m?.model_id || "") === "face-culling-onnx" ||
          String(m?.kind || m?.category || "").trim().toLowerCase() === "face"
      );
      if (faceModel) {
        state.capabilities.face_culling_ready = Boolean(faceModel.installed);
        updateFaceCullingStatusUI?.();
      }
      const clipVis = list.find((m) => String(m?.id || "") === "clip-vit-b32-vision-int8");
      const clipTxt = list.find((m) => String(m?.id || "") === "clip-vit-b32-text-int8");
      const siglipPack = list.find((m) => String(m?.id || "") === "siglip2-base-multilingual");
      if (clipVis && clipTxt) {
        state.capabilities.text_encoder_ready = Boolean(clipVis.installed && clipTxt.installed);
      }
      if (siglipPack) {
        state.capabilities.siglip2_ready = Boolean(siglipPack.installed);
      }
      syncAiSetupBanner();
      renderModelCatalog();
    } catch (err) {
      if (reqId !== modelCatalogRequestSeq) return;
      const errDiv = document.createElement("div");
      errDiv.className = "models-catalog-status is-error";
      errDiv.textContent = `Could not load model catalog: ${err.message}`;
      el.modelsCatalogList.replaceChildren(errDiv);
      if (el.modelsSummaryPill) el.modelsSummaryPill.textContent = "Unavailable";
    } finally {
      if (el.btnModelsRefresh) el.btnModelsRefresh.disabled = false;
    }
  }

  async function downloadCatalogModel(model) {
    const modelId = String(model?.id || model?.model_id || model?.name || "");
    if (!modelId || state.modelCatalogBusyIds.has(modelId)) return;
    const displayName = String(model?.label || model?.display_name || model?.name || modelId);
    state.modelCatalogBusyIds.add(modelId);
    renderModelCatalog();
    try {
      await apiFetch("/api/models/download", {
        method: "POST",
        body: { model_id: modelId },
      });
      showToast(`Downloaded "${displayName}".`, "success");
      await Promise.all([loadModelCatalog(), fetchAiModels ? fetchAiModels() : Promise.resolve()]);
    } catch (err) {
      showToast(`Download failed for "${displayName}": ${err.message}`, "error");
    } finally {
      state.modelCatalogBusyIds.delete(modelId);
      renderModelCatalog();
    }
  }

  async function confirmAndDeleteModel(model) {
    const modelId = String(model?.id || model?.model_id || model?.name || "");
    if (!modelId || state.modelCatalogBusyIds.has(modelId)) return;
    const displayName = String(model?.label || model?.display_name || model?.name || modelId);
    const sizeStr = formatModelSizeMb(model);
    const confirmed = await showConfirmModal(
      "Remove AI Model",
      `Remove "${displayName}"${sizeStr ? ` (${sizeStr})` : ""} from local storage? You can download it again at any time.`,
      "Remove"
    );
    if (!confirmed) return;

    state.modelCatalogBusyIds.add(modelId);
    renderModelCatalog();
    try {
      await apiFetch("/api/models/delete", {
        method: "POST",
        body: { model_id: modelId },
      });
      showToast(`Removed "${displayName}".`, "info");
      await Promise.all([loadModelCatalog(), fetchAiModels ? fetchAiModels() : Promise.resolve()]);
    } catch (err) {
      showToast(`Failed to remove "${displayName}": ${err.message}`, "error");
    } finally {
      state.modelCatalogBusyIds.delete(modelId);
      renderModelCatalog();
    }
  }

  function switchModelsTab(tab = "onnx") {
    const valid = tab === "vlm" || tab === "engines" ? tab : "onnx";
    state.modelsTab = valid;
    el.modelsTabsBar?.querySelectorAll("[data-models-tab]").forEach((btn) => {
      const active = btn.dataset.modelsTab === valid;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    el.modelsModal?.querySelectorAll("[data-models-pane]").forEach((pane) => {
      const active = pane.dataset.modelsPane === valid;
      pane.classList.toggle("hidden", !active);
      pane.hidden = !active;
    });
    if (valid === "vlm") {
      onVlmTabActivated?.();
    }
  }

  function openModelsModal(initialTab = "onnx") {
    if (!el.modelsModal) return;
    closeOtherOverlays?.();
    el.modelsModal.classList.remove("hidden");
    switchModelsTab(initialTab);
    el.btnModelsClose?.focus();
    loadModelCatalog();
  }

  function closeModelsModal() {
    if (!el.modelsModal) return;
    el.modelsModal.classList.add("hidden");
  }

  function bindEvents() {
    el.btnOpenModelManager?.addEventListener("click", (e) => {
      e.stopPropagation();
      closeSettingsPopover?.();
      openModelsModal();
    });
    el.btnOpenVlmManager?.addEventListener("click", (e) => {
      e.stopPropagation();
      openModelsModal("vlm");
    });
    el.modelsTabsBar?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-models-tab]");
      if (!btn) return;
      switchModelsTab(btn.dataset.modelsTab);
    });
    el.btnModelsCloseX?.addEventListener("click", closeModelsModal);
    el.btnModelsClose?.addEventListener("click", closeModelsModal);
    el.btnModelsRefresh?.addEventListener("click", () => {
      loadModelCatalog();
      if (state.modelsTab === "vlm") {
        onVlmTabActivated?.();
      }
    });
    el.modelsOcrSelector?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-ocr-engine]");
      if (!btn || btn.disabled) return;
      selectOcrEnginePreference(btn.dataset.ocrEngine);
    });
    el.modelsSemanticSelector?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-semantic-encoder]");
      if (!btn || btn.disabled) return;
      selectSemanticEncoderPreference(btn.dataset.semanticEncoder);
    });
    el.btnModelsOcrInstall?.addEventListener("click", installRapidOcrOneClick);
    el.btnModelsOcrWinLangs?.addEventListener("click", async () => {
      try {
        await apiFetch("/api/ocr/open-windows-languages", { method: "POST" });
        showToast("Opened Windows Language Settings (add German or other OCR languages).", "info");
      } catch (err) {
        showToast(`Could not open Windows Languages: ${err.message}`, "error");
      }
    });
    el.modelsModal?.addEventListener("click", (e) => {
      if (e.target === el.modelsModal) closeModelsModal();
    });

    // Personal Taste ("Cull like Me") — Settings → AI
    el.btnTasteTrain?.addEventListener("click", (e) => {
      e.stopPropagation();
      trainPersonalTaste();
    });
    el.btnTasteReset?.addEventListener("click", (e) => {
      e.stopPropagation();
      resetPersonalTaste();
    });

    // First-Run Lite Recommended AI Pack Banner
    el.btnAiSetupInstall?.addEventListener("click", () => {
      installRecommendedAiPack();
    });
    el.btnAiSetupManage?.addEventListener("click", () => {
      openModelsModal("onnx");
    });
    el.btnAiSetupDismiss?.addEventListener("click", () => {
      dismissAiSetupBanner();
    });
  }

  let _aiSetupBusy = false;

  function _getMissingRecommendedPacks() {
    const caps = state?.capabilities || {};
    const semanticReady = Boolean(caps.text_encoder_ready || caps.siglip2_ready);
    const faceReady = Boolean(caps.face_culling_ready);
    const packs = [];
    if (!semanticReady) {
      packs.push(
        { id: "clip-vit-b32-vision-int8", label: "CLIP Vision", mb: 85.0 },
        { id: "clip-vit-b32-text-int8", label: "CLIP Text", mb: 62.8 }
      );
    }
    if (!faceReady) {
      packs.push({ id: "face-culling-onnx", label: "Face & Blink Culling", mb: 4.9 });
    }
    return { semanticReady, faceReady, packs };
  }

  function syncAiSetupBanner() {
    if (!el.aiSetupBanner) return;
    if (!state?.aiSetupBootstrapped || state?.dismissedAiSetupBanner) {
      el.aiSetupBanner.classList.add("hidden");
      return;
    }
    const { semanticReady, faceReady, packs } = _getMissingRecommendedPacks();
    if (packs.length === 0) {
      el.aiSetupBanner.classList.add("hidden");
      return;
    }
    if (!_aiSetupBusy && el.aiSetupBannerText) {
      const totalMb = Math.round(packs.reduce((acc, p) => acc + p.mb, 0));
      if (!semanticReady && !faceReady) {
        el.aiSetupBannerText.textContent =
          `Lite Edition: Install recommended offline AI packs for Semantic Keyword Search & Blink/Eye-Focus Culling (~${totalMb} MB, verified SHA-256)?`;
      } else if (!semanticReady) {
        el.aiSetupBannerText.textContent =
          `Optional Offline AI: Install Semantic Keyword Search (CLIP Vision + Text, ~${totalMb} MB, verified SHA-256)?`;
      } else {
        el.aiSetupBannerText.textContent =
          `Optional Offline AI: Install Face & Blink/Eye-Focus Culling (~${totalMb} MB, verified SHA-256)?`;
      }
    }
    el.aiSetupBanner.classList.remove("hidden");
  }

  async function dismissAiSetupBanner() {
    state.dismissedAiSetupBanner = true;
    if (el.aiSetupBanner) el.aiSetupBanner.classList.add("hidden");
    try {
      await apiFetch("/api/settings", {
        method: "PATCH",
        body: { dismissed_ai_setup_banner: true },
      });
    } catch {
      // Best-effort persistence
    }
  }

  async function installRecommendedAiPack() {
    if (_aiSetupBusy) return;
    const { packs } = _getMissingRecommendedPacks();
    if (packs.length === 0) {
      syncAiSetupBanner();
      return;
    }
    _aiSetupBusy = true;
    if (el.btnAiSetupInstall) el.btnAiSetupInstall.disabled = true;
    if (el.btnAiSetupManage) el.btnAiSetupManage.disabled = true;
    if (el.btnAiSetupDismiss) el.btnAiSetupDismiss.disabled = true;

    try {
      for (let i = 0; i < packs.length; i += 1) {
        const pack = packs[i];
        if (el.btnAiSetupInstall) {
          el.btnAiSetupInstall.textContent = `Installing ${i + 1}/${packs.length}: ${pack.label}…`;
        }
        await apiFetch("/api/models/download", {
          method: "POST",
          body: { model_id: pack.id },
        });
      }
      await Promise.all([loadModelCatalog(), fetchAiModels ? fetchAiModels() : Promise.resolve()]);
      state.capabilities.text_encoder_ready = true;
      state.capabilities.face_culling_ready = true;
      updateFaceCullingStatusUI?.();
      showToast("Recommended offline AI packs installed — Semantic Search & Face Culling are ready!", "success");
    } catch (err) {
      showToast(`Offline AI pack install failed: ${err.message}`, "error");
    } finally {
      _aiSetupBusy = false;
      if (el.btnAiSetupInstall) {
        el.btnAiSetupInstall.disabled = false;
        el.btnAiSetupInstall.textContent = "Install in 1 Click";
      }
      if (el.btnAiSetupManage) el.btnAiSetupManage.disabled = false;
      if (el.btnAiSetupDismiss) el.btnAiSetupDismiss.disabled = false;
      syncAiSetupBanner();
    }
  }

  return {
    openModelsModal,
    closeModelsModal,
    switchModelsTab,
    loadModelCatalog,
    loadTasteStatus,
    renderGpuHintBanner,
    syncAiSetupBanner,
    installRecommendedAiPack,
    dismissAiSetupBanner,
    bindEvents,
  };
}
