/**
 * DupFinder Pro v9.7.0 — Local VLM Co-Pilot UI & Windows 1-Click Opt-In LLM Manager
 * Zero-Build Vanilla ES Module — Strict CSP compliant (zero inline event handlers, zero window.alert/confirm/prompt).
 */

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getBasename(p) {
  const s = String(p || "");
  const idx = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return idx >= 0 ? s.slice(idx + 1) : s;
}

function formatByteSize(bytes) {
  const b = Number(bytes || 0);
  if (!Number.isFinite(b) || b <= 0) return "0 MB";
  if (b >= 1e9) return `${(b / 1e9).toFixed(2)} GB`;
  return `${(b / 1e6).toFixed(0)} MB`;
}

const DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434";
const DEFAULT_OPENAI_URL = "http://127.0.0.1:8080/v1";

const COMPARE_PRESETS = [
  "Natural expressions & calm background",
  "Sharpest & best composition",
  "Natürlichste Gesichter & ruhiger Hintergrund",
];

const FILTER_PRESETS = [
  "Someone smiling with a mountain in background, no car",
  "Person lacht mit Berg im Hintergrund, aber kein Auto",
  "Outdoor sunset portrait without sunglasses",
];

export function createVlmController(deps) {
  const {
    settingsPanelEl,
    modalEl,
    modalTitleEl,
    modalSubtitleEl,
    modalBodyEl,
    modalCloseXEl,
    modalCloseEl,
    apiFetch,
    showToast,
    onUndoRedoUpdate,
    onRefreshAfterXmp,
    onOpenSettingsAi,
    onSelectLibraryMatches,
    onOpenSurvey,
    onSaveCompareWinners,
    getSavedWinnerPaths,
  } = deps;

  let statusData = null;
  let pullPollTimer = null;
  let installPollTimer = null;
  let jobPollTimer = null;
  let pendingDeleteModel = null;
  let pendingDeleteTimer = null;
  let installFallbackUrl = null;
  let settingsBusy = false;
  let benchmarkBusyModel = null; // model id currently benchmarking, or "__all__"
  const benchmarkResults = new Map(); // model id (lowercase) -> result object

  // Modal state
  const modalState = {
    open: false,
    mode: "compare", // "compare" | "caption" | "filter"
    paths: [],
    compareQuestion: COMPARE_PRESETS[0],
    compareBusy: false,
    compareResult: null,
    compareMarkedWinners: new Set(),
    compareDimNonWinners: true,
    compareSavingXmp: false,
    compareDirty: false,
    onFocusWinner: null,
    captionLang: "de",
    captionStyle: "concise",
    captionIncludeTags: true,
    captionSaving: false,
    filterCondition: "",
    onSelectMatches: null,
    onOpenSurveyOverride: null,
    job: null,
    error: "",
  };

  function _clearDeleteConfirm() {
    pendingDeleteModel = null;
    if (pendingDeleteTimer) {
      clearTimeout(pendingDeleteTimer);
      pendingDeleteTimer = null;
    }
  }

  function _stopPullPolling() {
    if (pullPollTimer) {
      clearInterval(pullPollTimer);
      pullPollTimer = null;
    }
  }

  function _stopInstallPolling() {
    if (installPollTimer) {
      clearInterval(installPollTimer);
      installPollTimer = null;
    }
  }

  function _stopJobPolling() {
    if (jobPollTimer) {
      clearInterval(jobPollTimer);
      jobPollTimer = null;
    }
  }

  function _attachImgFallbacks(root) {
    if (!root) return;
    root.querySelectorAll("img[data-vlm-thumb]").forEach((img) => {
      img.addEventListener("error", () => {
        img.style.display = "none";
      });
    });
  }

  // ==========================================================================
  // A. Settings → AI Panel
  // ==========================================================================
  function _hydrateBenchmarksFromStatus(st) {
    const raw = st && typeof st.benchmarks === "object" && !Array.isArray(st.benchmarks) ? st.benchmarks : null;
    if (!raw) return;
    for (const [k, v] of Object.entries(raw)) {
      if (!k || !v || typeof v !== "object") continue;
      const lowKey = String(k).trim().toLowerCase();
      if (!lowKey) continue;
      const inferSec = typeof v.infer_sec === "number" ? v.infer_sec : Number(v.elapsed_sec || 0);
      benchmarkResults.set(lowKey, {
        ok: v.ok !== undefined ? Boolean(v.ok) : (inferSec > 0 && v.speed_tier !== "error"),
        model: String(v.model || k),
        ...v,
      });
    }
  }

  function _findFastestRecommendation(activeModel, installedList, provider) {
    const activeKey = String(activeModel || "").trim().toLowerCase();
    if (!activeKey) return null;
    const activeEntry = benchmarkResults.get(activeKey);
    if (!activeEntry || !activeEntry.ok) return null;
    const activeInfer = Number(
      typeof activeEntry.infer_sec === "number" ? activeEntry.infer_sec : activeEntry.elapsed_sec || 0
    );
    if (!Number.isFinite(activeInfer) || activeInfer <= 0) return null;

    const installedSet = new Set();
    if (provider === "ollama" && Array.isArray(installedList)) {
      for (const m of installedList) {
        const name = String(m?.name || "").trim().toLowerCase();
        if (!name) continue;
        installedSet.add(name);
        if (name.endsWith(":latest")) installedSet.add(name.slice(0, -7));
      }
    }

    let best = null;
    for (const [key, r] of benchmarkResults.entries()) {
      if (!r || !r.ok) continue;
      if (installedSet.size > 0 && !installedSet.has(key) && !installedSet.has(`${key}:latest`)) {
        continue;
      }
      const infer = Number(typeof r.infer_sec === "number" ? r.infer_sec : r.elapsed_sec || 0);
      if (!Number.isFinite(infer) || infer <= 0) continue;
      const modelName = String(r.model || key);
      if (!best || infer < best.inferSec) {
        best = { key, model: modelName, inferSec: infer };
      }
    }
    if (!best || best.key === activeKey) return null;
    if (activeInfer / best.inferSec < 1.5) return null;
    return {
      fastestModel: best.model,
      fastestSec: best.inferSec,
      activeModel: String(activeModel),
      activeSec: activeInfer,
    };
  }

  async function loadSettingsPanel({ provider = "", baseUrl = "", force = false } = {}) {
    if (!settingsPanelEl) return null;
    try {
      const qs = new URLSearchParams();
      if (provider) qs.set("provider", provider);
      if (baseUrl) qs.set("base_url", baseUrl);
      if (force) qs.set("force", "true");
      const url = qs.toString() ? `/api/vlm/status?${qs.toString()}` : "/api/vlm/status";
      statusData = await apiFetch(url);
      _hydrateBenchmarksFromStatus(statusData);
      renderSettingsPanel();
      if (statusData?.pull?.running && !pullPollTimer) {
        _startPullPolling();
      }
      if (statusData?.ollama_install?.running && !installPollTimer) {
        _startInstallPolling();
      }
      return statusData;
    } catch (err) {
      settingsPanelEl.innerHTML = `<div class="settings-hint">Local VLM status unavailable: ${escapeHtml(err.message)}</div>`;
      return null;
    }
  }

  function _startInstallPolling() {
    _stopInstallPolling();
    installPollTimer = setInterval(async () => {
      try {
        const inst = await apiFetch("/api/vlm/ollama/install/status");
        if (statusData) statusData.ollama_install = inst;
        _updateInstallProgressDom(inst);
        if (!inst?.running) {
          _stopInstallPolling();
          if (inst?.error) {
            if (inst?.fallback_url) installFallbackUrl = String(inst.fallback_url);
            showToast(`Ollama install issue: ${inst.error}`, "error");
          } else if (inst?.cancelled) {
            showToast("Ollama installation cancelled.", "info");
          } else if (inst?.done) {
            showToast(inst.message || "Ollama installed and ready!", "success");
          }
          await loadSettingsPanel({ force: true });
        }
      } catch {
        _stopInstallPolling();
      }
    }, 900);
  }

  function _updateInstallProgressDom(inst) {
    if (!settingsPanelEl) return;
    const box = settingsPanelEl.querySelector("#vlm-ollama-install-progress");
    if (!box) return;
    if (!inst || !inst.running) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const pct = Math.max(0, Math.min(100, Math.round(Number(inst.pct || 0))));
    const stageEl = box.querySelector("#vlm-install-stage-label");
    const pctEl = box.querySelector("#vlm-install-pct-label");
    const fillEl = box.querySelector("#vlm-install-fill");
    if (stageEl) stageEl.textContent = String(inst.message || "Installing Ollama…");
    if (pctEl) pctEl.textContent = inst.indeterminate && pct < 10 ? "Working…" : `${pct}%`;
    if (fillEl) {
      fillEl.classList.toggle("is-indeterminate", Boolean(inst.indeterminate && pct < 10));
      fillEl.style.width = `${Math.max(4, pct)}%`;
    }
  }

  function _startPullPolling() {
    _stopPullPolling();
    pullPollTimer = setInterval(async () => {
      try {
        const pull = await apiFetch("/api/vlm/models/pull/status");
        if (statusData) statusData.pull = pull;
        _updatePullProgressDom(pull);
        if (!pull?.running) {
          _stopPullPolling();
          if (pull?.error) {
            showToast(`Model download failed: ${pull.error}`, "error");
          } else if (pull?.cancelled) {
            showToast(`Cancelled download of ${pull.model || "model"}.`, "info");
          } else if (pull?.done) {
            showToast(`Downloaded ${pull.model || "Vision LLM"} successfully!`, "success");
          }
          await loadSettingsPanel({ force: true });
        }
      } catch {
        _stopPullPolling();
      }
    }, 900);
  }

  function _updatePullProgressDom(pull) {
    if (!settingsPanelEl) return;
    const box = settingsPanelEl.querySelector("#vlm-pull-progress-box");
    if (!box) return;
    if (!pull || !pull.running) {
      box.classList.add("hidden");
      return;
    }
    box.classList.remove("hidden");
    const pct = Math.max(0, Math.min(100, Math.round(Number(pull.pct || 0))));
    const bytesTxt =
      Number(pull.total_bytes || 0) > 0
        ? `${formatByteSize(pull.completed_bytes)} / ${formatByteSize(pull.total_bytes)} (${pct}%)`
        : `${pct}%`;
    const lbl = box.querySelector("#vlm-pull-status-text");
    const fill = box.querySelector("#vlm-pull-progress-fill");
    if (lbl) lbl.textContent = `Downloading ${pull.model || "model"} — ${pull.status || "pulling"} · ${bytesTxt}`;
    if (fill) fill.style.width = `${pct}%`;
  }

  function _formatBenchResultHtml(modelId) {
    const key = String(modelId || "").toLowerCase();
    const isRunningThis = benchmarkBusyModel === modelId;
    if (isRunningThis) {
      return `<div class="vlm-bench-result is-running"><span class="autotag-spinner" aria-hidden="true"></span><span>Running mini vision test (256&times;256)&hellip;</span></div>`;
    }
    const r = benchmarkResults.get(key);
    if (!r) return "";
    if (!r.ok) {
      return `
        <div class="vlm-bench-result is-error">
          <span class="vlm-bench-badge is-error">&#10005; Failed (${Number(r.elapsed_sec || 0).toFixed(1)}s)</span>
          <span class="vlm-bench-reply" title="${escapeHtml(r.error || "")}">${escapeHtml(r.error || "Timeout / error")}</span>
        </div>
      `;
    }
    const tier = String(r.speed_tier || "medium");
    const tierLabel = tier === "fast" ? "Fast" : tier === "slow" ? "Slow" : "Medium";
    const inferSec = Number(typeof r.infer_sec === "number" ? r.infer_sec : r.elapsed_sec || 0);
    const tokStr =
      typeof r.tokens_per_sec === "number" && r.tokens_per_sec > 0
        ? ` &middot; ${r.tokens_per_sec.toFixed(1)} tok/s`
        : "";
    const loadMetaHtml =
      typeof r.load_sec === "number" && r.load_sec > 0.3
        ? `<span class="vlm-bench-load" title="One-time cold load from disk into RAM (stays warm for 10 min)">cold load ${r.load_sec.toFixed(1)}s</span>`
        : "";
    const sample = String(r.sample_reply || "").trim();
    const replyHtml = sample
      ? `<span class="vlm-bench-reply" title="${escapeHtml(sample)}">&ldquo;${escapeHtml(sample)}&rdquo;</span>`
      : `<span class="vlm-bench-reply is-empty">(no visible text returned)</span>`;
    return `
      <div class="vlm-bench-result is-${escapeHtml(tier)}">
        <div class="vlm-bench-head-row">
          <span class="vlm-bench-badge is-${escapeHtml(tier)}">&#9889; ${inferSec.toFixed(1)}s${tokStr} &middot; ${tierLabel}</span>
          ${loadMetaHtml}
        </div>
        ${replyHtml}
      </div>
    `;
  }

  function renderSettingsPanel() {
    if (!settingsPanelEl) return;
    const st = statusData || {};
    const enabled = Boolean(st.enabled);
    const provider = st.provider === "openai_compat" ? "openai_compat" : "ollama";
    const baseUrl = String(st.base_url || (provider === "ollama" ? DEFAULT_OLLAMA_URL : DEFAULT_OPENAI_URL));
    const model = String(st.model || "qwen2.5vl:3b");
    const language = ["auto", "de", "en"].includes(st.language) ? st.language : "auto";
    const reachable = Boolean(st.reachable);
    const ollamaFound = Boolean(st.ollama_binary_found);
    const catalog = Array.isArray(st.catalog) ? st.catalog : [];
    const installedList = Array.isArray(st.installed_models) ? st.installed_models : [];
    const pull = st.pull || {};
    const pullRunning = Boolean(pull.running);

    const pillCls = reachable ? "selection-pill has-selection" : "selection-pill";
    const pillTxt = reachable
      ? `Connected (${provider === "ollama" ? "Ollama" : "OpenAI-Compat"})`
      : enabled
        ? "Offline / Not Running"
        : "Opt-In Disabled";

    // Build active model dropdown options from installed + catalog + current model
    const modelNames = new Set();
    if (model) modelNames.add(model);
    for (const m of installedList) if (m?.name) modelNames.add(String(m.name));
    for (const c of catalog) if (c?.id) modelNames.add(String(c.id));
    const modelOptsHtml = [...modelNames]
      .map((mName) => `<option value="${escapeHtml(mName)}" ${mName === model ? "selected" : ""}>${escapeHtml(mName)}</option>`)
      .join("");

    // Windows 1-Click Setup Banner when Ollama is selected and not yet reachable
    const ollamaInstall = st.ollama_install || {};
    const installRunning = Boolean(ollamaInstall.running);
    const installPct = Math.max(0, Math.min(100, Math.round(Number(ollamaInstall.pct || 0))));
    let setupCardHtml = "";
    if (provider === "ollama" && !reachable) {
      const actionBtn = ollamaFound
        ? `<button type="button" class="btn btn-primary btn-xs" id="btn-vlm-ollama-start" ${settingsBusy ? "disabled" : ""}>Start Local Ollama</button>`
        : `<button type="button" class="btn btn-primary btn-xs" id="btn-vlm-ollama-install" ${settingsBusy || installRunning ? "disabled" : ""}>${installRunning ? "Installing Ollama…" : "Install Ollama (Windows Opt-In)"}</button>`;
      const fallbackLinkHtml = installFallbackUrl
        ? `<a class="link-btn vlm-fallback-link" href="${escapeHtml(installFallbackUrl)}" target="_blank" rel="noopener noreferrer">Download Installer (ollama.com) &#8599;</a>`
        : "";
      setupCardHtml = `
        <div class="vlm-setup-card">
          <div class="vlm-setup-top-row">
            <div class="vlm-setup-text">
              <strong>${ollamaFound ? "Ollama detected locally" : installRunning ? "Installing Ollama via Windows winget…" : "Ollama not detected yet"}</strong>
              <span>${ollamaFound ? "Click Start Local Ollama to launch the 127.0.0.1 service without opening a terminal." : "Install Ollama once (100% local, zero cloud calls) to pull Vision-LLMs with 1 click."}</span>
            </div>
            <div class="vlm-setup-actions">
              ${actionBtn}
              ${fallbackLinkHtml}
            </div>
          </div>
          <div class="vlm-progress-box vlm-install-progress-box ${installRunning ? "" : "hidden"}" id="vlm-ollama-install-progress">
            <div class="vlm-progress-head">
              <span id="vlm-install-stage-label">${escapeHtml(ollamaInstall.message || "Downloading Ollama installer (~700 MB)…")}</span>
              <span class="vlm-progress-meta" id="vlm-install-pct-label">${ollamaInstall.indeterminate && installPct < 10 ? "Working…" : `${installPct}%`}</span>
            </div>
            <div class="vlm-progress-track">
              <div class="vlm-progress-fill ${ollamaInstall.indeterminate && installPct < 10 ? "is-indeterminate" : ""}" id="vlm-install-fill" style="width: ${Math.max(4, installPct)}%"></div>
            </div>
            <div class="vlm-progress-foot">
              <button type="button" class="btn btn-danger-soft btn-xs" id="btn-vlm-ollama-install-cancel">Cancel Install</button>
            </div>
          </div>
        </div>
      `;
    }

    // Curated Vision-LLM Catalog
    const catalogRowsHtml = catalog
      .map((item) => {
        const id = String(item.id || "");
        const installed = Boolean(item.installed);
        const isActive = id === model;
        const isConfirmDel = pendingDeleteModel === id;
        const tags = Array.isArray(item.tags) ? item.tags : [];
        const tagsHtml = tags
          .map((t) => {
            const raw = String(t || "");
            const low = raw.toLowerCase();
            const extraCls =
              low === "cpu-fast" || low === "mini" ? " is-fast" : low === "heavy" ? " is-heavy" : "";
            return `<span class="vlm-tag-pill${extraCls}">${escapeHtml(raw)}</span>`;
          })
          .join("");

        let actionsHtml = "";
        if (installed) {
          const isBenching = benchmarkBusyModel !== null;
          actionsHtml = `
            <span class="model-status-badge model-status-installed">Installed</span>
            ${
              isActive
                ? `<span class="pill pill-sim">Active &#10003;</span>`
                : `<button type="button" class="btn btn-secondary btn-xs" data-vlm-use="${escapeHtml(id)}">Use</button>`
            }
            <button type="button" class="btn btn-secondary btn-xs" data-vlm-bench="${escapeHtml(id)}" ${!reachable || isBenching ? "disabled" : ""} title="Run a quick 256×256 vision speed &amp; accuracy test">${benchmarkBusyModel === id ? "Testing…" : "&#9889; Test"}</button>
            <button type="button" class="btn ${isConfirmDel ? "btn-danger" : "btn-danger-soft"} btn-xs" data-vlm-delete="${escapeHtml(id)}" ${isBenching ? "disabled" : ""}>${isConfirmDel ? "Confirm Remove?" : "Remove"}</button>
          `;
        } else {
          actionsHtml = `
            <button type="button" class="btn btn-primary btn-xs" data-vlm-pull="${escapeHtml(id)}" ${!reachable || pullRunning || provider !== "ollama" ? "disabled" : ""} title="${!reachable ? "Start Ollama first to download models" : "Download model locally via Ollama"}">Download (Opt-In)</button>
          `;
        }
        const benchHtml = installed ? _formatBenchResultHtml(id) : "";

        return `
          <div class="vlm-model-row">
            <div class="vlm-model-info">
              <div class="vlm-model-head">
                <strong>${escapeHtml(item.name || id)}</strong>
                <span class="vlm-model-meta">~${Number(item.size_gb || 0).toFixed(1)} GB &middot; ${Number(item.min_ram_gb || 8)}+ GB RAM</span>
              </div>
              <div class="vlm-model-desc">${escapeHtml(item.desc || "")}</div>
              ${tagsHtml ? `<div class="vlm-model-tags">${tagsHtml}</div>` : ""}
              ${benchHtml}
            </div>
            <div class="vlm-model-actions">${actionsHtml}</div>
          </div>
        `;
      })
      .join("");

    const pullPct = Math.max(0, Math.min(100, Math.round(Number(pull.pct || 0))));
    const pullBytes =
      Number(pull.total_bytes || 0) > 0
        ? `${formatByteSize(pull.completed_bytes)} / ${formatByteSize(pull.total_bytes)} (${pullPct}%)`
        : `${pullPct}%`;
    const fastestRec = _findFastestRecommendation(model, installedList, provider);
    const fastestBannerHtml = fastestRec
      ? `
        <div class="vlm-fastest-banner" id="vlm-fastest-banner" role="status" style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;padding:8px 10px;border-radius:var(--radius-sm);border:1px solid rgba(16,185,129,0.45);background:rgba(16,185,129,0.12);font-size:11.5px;color:var(--text-primary);margin-top:8px;">
          <div>
            <strong>Faster VLM available:</strong>
            <span><code>${escapeHtml(fastestRec.fastestModel)}</code> ran in ${fastestRec.fastestSec.toFixed(1)}s vs ${fastestRec.activeSec.toFixed(1)}s on <code>${escapeHtml(fastestRec.activeModel)}</code>.</span>
          </div>
          <button type="button" class="btn btn-primary btn-xs" id="btn-vlm-use-fastest" data-vlm-fastest-model="${escapeHtml(fastestRec.fastestModel)}">Use Fastest (${escapeHtml(fastestRec.fastestModel)} &middot; ${fastestRec.fastestSec.toFixed(1)}s)</button>
        </div>
      `
      : "";

    settingsPanelEl.innerHTML = `
      <div class="vlm-settings-head">
        <span class="settings-section-title">Local VLM Co-Pilot (Vision-LLM)</span>
        <span class="${pillCls}" id="vlm-settings-status-pill">${escapeHtml(pillTxt)}</span>
      </div>

      <label class="settings-toggle-row" for="chk-vlm-enabled">
        <input type="checkbox" id="chk-vlm-enabled" class="file-checkbox" ${enabled ? "checked" : ""} />
        <span>Enable Local VLM Co-Pilot (100% Local &middot; 127.0.0.1 only)</span>
      </label>

      <div class="vlm-config-grid">
        <div class="vlm-field">
          <label class="settings-sub-label" for="select-vlm-provider">Provider</label>
          <select class="input-select select-compact" id="select-vlm-provider">
            <option value="ollama" ${provider === "ollama" ? "selected" : ""}>Ollama (Recommended for Windows)</option>
            <option value="openai_compat" ${provider === "openai_compat" ? "selected" : ""}>llama.cpp / LM Studio (OpenAI-Compatible)</option>
          </select>
        </div>
        <div class="vlm-field">
          <label class="settings-sub-label" for="input-vlm-base-url">Local Endpoint (127.0.0.1)</label>
          <input type="text" class="input-text input-compact" id="input-vlm-base-url" value="${escapeHtml(baseUrl)}" autocomplete="off" spellcheck="false" />
        </div>
        <div class="vlm-field">
          <label class="settings-sub-label" for="select-vlm-model">Active Vision Model</label>
          <select class="input-select select-compact" id="select-vlm-model">${modelOptsHtml}</select>
        </div>
        <div class="vlm-field">
          <label class="settings-sub-label" for="select-vlm-language">Output Language</label>
          <select class="input-select select-compact" id="select-vlm-language">
            <option value="auto" ${language === "auto" ? "selected" : ""}>Auto</option>
            <option value="de" ${language === "de" ? "selected" : ""}>Deutsch</option>
            <option value="en" ${language === "en" ? "selected" : ""}>English</option>
          </select>
        </div>
      </div>

      <div class="settings-popover-footer">
        <button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-test">Test Connection</button>
        <button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-bench-all" ${!reachable || benchmarkBusyModel !== null ? "disabled" : ""} title="Run a quick 256×256 vision speed test on all installed models">${benchmarkBusyModel !== null ? "Benchmarking…" : "&#9889; Benchmark Installed"}</button>
        <button type="button" class="btn btn-primary btn-xs" id="btn-vlm-save">Save VLM Settings</button>
      </div>
      ${fastestBannerHtml}
      ${provider !== "ollama" ? _formatBenchResultHtml(model) : ""}

      ${setupCardHtml}

      <div class="vlm-pull-progress-box ${pullRunning ? "" : "hidden"}" id="vlm-pull-progress-box" role="status" aria-live="polite">
        <div class="vlm-pull-progress-meta">
          <span id="vlm-pull-status-text">Downloading ${escapeHtml(pull.model || "model")} — ${escapeHtml(pull.status || "pulling")} &middot; ${escapeHtml(pullBytes)}</span>
          <button type="button" class="btn btn-danger-soft btn-xs" id="btn-vlm-pull-cancel">Cancel</button>
        </div>
        <div class="progress-track">
          <div class="progress-fill" id="vlm-pull-progress-fill" style="width:${pullPct}%"></div>
        </div>
      </div>

      ${
        provider === "ollama"
          ? `
            <div class="vlm-catalog-wrap">
              <div class="settings-sub-label">Curated Vision-LLM Catalog (1-Click Opt-In)</div>
              <div class="vlm-catalog-list">${catalogRowsHtml}</div>
              <div class="vlm-custom-pull-row">
                <input type="text" class="input-text input-compact" id="input-vlm-custom-model" placeholder="Custom Ollama tag (e.g. qwen2.5vl:3b)..." autocomplete="off" spellcheck="false" />
                <button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-pull-custom" ${!reachable || pullRunning ? "disabled" : ""}>Pull</button>
              </div>
            </div>
          `
          : ""
      }
    `;

    _bindSettingsPanelEvents();
  }

  function _readSettingsForm() {
    const enabled = Boolean(settingsPanelEl?.querySelector("#chk-vlm-enabled")?.checked);
    const provider = settingsPanelEl?.querySelector("#select-vlm-provider")?.value || "ollama";
    const base_url = String(settingsPanelEl?.querySelector("#input-vlm-base-url")?.value || "").trim();
    const model = String(settingsPanelEl?.querySelector("#select-vlm-model")?.value || "qwen2.5vl:3b").trim();
    const language = settingsPanelEl?.querySelector("#select-vlm-language")?.value || "auto";
    return {
      vlm_enabled: enabled,
      vlm_provider: provider,
      vlm_base_url: base_url || (provider === "ollama" ? DEFAULT_OLLAMA_URL : DEFAULT_OPENAI_URL),
      vlm_model: model,
      vlm_language: language,
    };
  }

  function _bindSettingsPanelEvents() {
    if (!settingsPanelEl) return;

    const providerSel = settingsPanelEl.querySelector("#select-vlm-provider");
    const urlInput = settingsPanelEl.querySelector("#input-vlm-base-url");
    providerSel?.addEventListener("change", () => {
      const next = providerSel.value;
      const curUrl = String(urlInput?.value || "").trim();
      if (next === "openai_compat" && (!curUrl || curUrl === DEFAULT_OLLAMA_URL)) {
        if (urlInput) urlInput.value = DEFAULT_OPENAI_URL;
      } else if (next === "ollama" && (!curUrl || curUrl === DEFAULT_OPENAI_URL)) {
        if (urlInput) urlInput.value = DEFAULT_OLLAMA_URL;
      }
      loadSettingsPanel({ provider: next, baseUrl: urlInput?.value || "" });
    });

    settingsPanelEl.querySelector("#btn-vlm-test")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const form = _readSettingsForm();
      const st = await loadSettingsPanel({ provider: form.vlm_provider, baseUrl: form.vlm_base_url, force: true });
      if (st?.reachable) {
        showToast(`Local VLM reachable at ${st.base_url} (${(st.installed_models || []).length} model(s)).`, "success");
      } else {
        showToast(st?.error || "Local VLM endpoint not reachable.", "warning");
      }
    });

    const _runSingleBenchmark = async (modelId, { quiet = false } = {}) => {
      const form = _readSettingsForm();
      const targetModel = String(modelId || form.vlm_model || "").trim();
      if (!targetModel) return null;
      benchmarkBusyModel = targetModel;
      renderSettingsPanel();
      try {
        const res = await apiFetch("/api/vlm/benchmark", {
          method: "POST",
          body: {
            model: targetModel,
            provider: form.vlm_provider,
            base_url: form.vlm_base_url,
          },
        });
        benchmarkResults.set(targetModel.toLowerCase(), res);
        if (!quiet) {
          if (res?.ok) {
            const infer = Number(typeof res.infer_sec === "number" ? res.infer_sec : res.elapsed_sec || 0);
            const tok = res.tokens_per_sec ? ` · ${res.tokens_per_sec} tok/s` : "";
            showToast(`${targetModel}: ${infer.toFixed(1)}s inference${tok} (${res.speed_tier})`, "success");
          } else {
            showToast(`${targetModel} benchmark failed: ${res?.error || "timeout"}`, "error");
          }
        }
        return res;
      } catch (err) {
        const failObj = {
          ok: false,
          model: targetModel,
          elapsed_sec: 0,
          speed_tier: "error",
          error: err.message,
        };
        benchmarkResults.set(targetModel.toLowerCase(), failObj);
        if (!quiet) showToast(`${targetModel} benchmark error: ${err.message}`, "error");
        return failObj;
      }
    };

    settingsPanelEl.querySelectorAll("[data-vlm-bench]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        if (benchmarkBusyModel !== null) return;
        const tag = btn.dataset.vlmBench;
        if (!tag) return;
        try {
          await _runSingleBenchmark(tag, { quiet: false });
        } finally {
          benchmarkBusyModel = null;
          renderSettingsPanel();
        }
      });
    });

    settingsPanelEl.querySelector("#btn-vlm-bench-all")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (benchmarkBusyModel !== null) return;
      const form = _readSettingsForm();
      const catalogInstalled = (Array.isArray(statusData?.catalog) ? statusData.catalog : [])
        .filter((c) => c?.installed && c?.id)
        .map((c) => String(c.id));
      const targets =
        form.vlm_provider === "ollama" && catalogInstalled.length > 0
          ? catalogInstalled
          : [form.vlm_model].filter(Boolean);
      if (!targets.length) {
        showToast("No installed Vision-LLM models found to benchmark.", "warning");
        return;
      }
      showToast(`Benchmarking ${targets.length} installed VLM model(s)…`, "info");
      let fastest = null;
      try {
        for (const mid of targets) {
          const r = await _runSingleBenchmark(mid, { quiet: true });
          const rInfer = Number(typeof r?.infer_sec === "number" ? r.infer_sec : r?.elapsed_sec || 0);
          const fInfer = Number(typeof fastest?.infer_sec === "number" ? fastest.infer_sec : fastest?.elapsed_sec || 0);
          if (r?.ok && (!fastest || rInfer < fInfer)) {
            fastest = r;
          }
        }
        if (fastest) {
          const fInfer = Number(typeof fastest.infer_sec === "number" ? fastest.infer_sec : fastest.elapsed_sec || 0);
          const tok = fastest.tokens_per_sec ? ` (${fastest.tokens_per_sec} tok/s)` : "";
          showToast(
            `Benchmark done — fastest: ${fastest.model} in ${fInfer.toFixed(1)}s inference${tok}.`,
            "success"
          );
        } else {
          showToast("Benchmark completed with errors — check results on each model card.", "warning");
        }
      } finally {
        benchmarkBusyModel = null;
        renderSettingsPanel();
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-use-fastest")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const btn = e.currentTarget;
      const fastestModel = String(btn?.dataset?.vlmFastestModel || "").trim();
      if (!fastestModel) return;
      try {
        await apiFetch("/api/settings", {
          method: "PATCH",
          body: { vlm_enabled: true, vlm_model: fastestModel },
        });
        showToast(`Active Local VLM switched to ${fastestModel}.`, "success");
        await loadSettingsPanel();
      } catch (err) {
        showToast(`Failed to switch model: ${err.message}`, "error");
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-save")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const patch = _readSettingsForm();
      try {
        await apiFetch("/api/settings", { method: "PATCH", body: patch });
        showToast("Local VLM settings saved.", "success");
        await loadSettingsPanel({ provider: patch.vlm_provider, baseUrl: patch.vlm_base_url });
      } catch (err) {
        showToast(`Failed to save VLM settings: ${err.message}`, "error");
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-ollama-start")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      settingsBusy = true;
      renderSettingsPanel();
      try {
        const res = await apiFetch("/api/vlm/ollama/start", { method: "POST", body: {} });
        showToast(res?.message || (res?.running ? "Local Ollama started." : "Could not start Ollama."), res?.running ? "success" : "warning");
        await loadSettingsPanel({ force: true });
      } catch (err) {
        showToast(`Could not start Ollama: ${err.message}`, "error");
      } finally {
        settingsBusy = false;
        renderSettingsPanel();
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-ollama-install")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      settingsBusy = true;
      renderSettingsPanel();
      try {
        const res = await apiFetch("/api/vlm/ollama/install", { method: "POST", body: {} });
        if (res?.fallback_url) installFallbackUrl = String(res.fallback_url);
        if (statusData && res?.running) {
          statusData.ollama_install = res;
        }
        showToast(res?.message || "Ollama installer started.", res?.started || res?.already_installed ? "success" : "info");
        if (res?.running || res?.started) {
          settingsBusy = false;
          renderSettingsPanel();
          _startInstallPolling();
          return;
        }
        await loadSettingsPanel();
      } catch (err) {
        showToast(`Ollama install failed: ${err.message}`, "error");
      } finally {
        settingsBusy = false;
        renderSettingsPanel();
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-ollama-install-cancel")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await apiFetch("/api/vlm/ollama/install/cancel", { method: "POST", body: {} });
        showToast("Cancelling Ollama installation…", "info");
      } catch (err) {
        showToast(`Cancel failed: ${err.message}`, "error");
      }
    });

    settingsPanelEl.querySelector("#btn-vlm-pull-cancel")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      try {
        await apiFetch("/api/vlm/models/pull/cancel", { method: "POST", body: {} });
        showToast("Cancelling model download…", "info");
      } catch (err) {
        showToast(`Cancel failed: ${err.message}`, "error");
      }
    });

    settingsPanelEl.querySelectorAll("[data-vlm-pull]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        await _triggerModelPull(btn.dataset.vlmPull);
      });
    });

    settingsPanelEl.querySelector("#btn-vlm-pull-custom")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      const inp = settingsPanelEl.querySelector("#input-vlm-custom-model");
      const tag = String(inp?.value || "").trim();
      if (!tag) {
        showToast("Enter an Ollama model tag first (e.g. qwen2.5vl:3b).", "warning");
        inp?.focus();
        return;
      }
      await _triggerModelPull(tag);
    });

    settingsPanelEl.querySelectorAll("[data-vlm-use]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const tag = btn.dataset.vlmUse;
        if (!tag) return;
        try {
          await apiFetch("/api/settings", { method: "PATCH", body: { vlm_enabled: true, vlm_model: tag } });
          showToast(`Active Local VLM set to ${tag}.`, "success");
          await loadSettingsPanel();
        } catch (err) {
          showToast(`Failed to select model: ${err.message}`, "error");
        }
      });
    });

    settingsPanelEl.querySelectorAll("[data-vlm-delete]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const tag = btn.dataset.vlmDelete;
        if (!tag) return;
        if (pendingDeleteModel !== tag) {
          _clearDeleteConfirm();
          pendingDeleteModel = tag;
          renderSettingsPanel();
          pendingDeleteTimer = setTimeout(() => {
            _clearDeleteConfirm();
            renderSettingsPanel();
          }, 4500);
          return;
        }
        _clearDeleteConfirm();
        try {
          await apiFetch("/api/vlm/models/delete", {
            method: "POST",
            body: { model: tag, base_url: statusData?.base_url },
          });
          benchmarkResults.delete(String(tag).toLowerCase());
          if (statusData?.benchmarks && typeof statusData.benchmarks === "object") {
            delete statusData.benchmarks[String(tag).toLowerCase()];
          }
          showToast(`Removed model "${tag}".`, "info");
          await loadSettingsPanel({ force: true });
        } catch (err) {
          showToast(`Remove failed: ${err.message}`, "error");
        }
      });
    });
  }

  async function _triggerModelPull(tag) {
    if (!tag) return;
    try {
      await apiFetch("/api/vlm/models/pull", {
        method: "POST",
        body: { model: tag, base_url: statusData?.base_url },
      });
      showToast(`Started downloading "${tag}" via local Ollama…`, "info");
      if (statusData) {
        statusData.pull = { running: true, model: tag, status: "starting", pct: 0 };
      }
      renderSettingsPanel();
      _startPullPolling();
    } catch (err) {
      showToast(`Download failed to start: ${err.message}`, "error");
    }
  }

  // ==========================================================================
  // B. Unified Local VLM Co-Pilot Modal (Compare / Caption / Logical Filter)
  // ==========================================================================
  async function _ensureStatusForModal() {
    try {
      statusData = await apiFetch("/api/vlm/status?force=true");
      _hydrateBenchmarksFromStatus(statusData);
    } catch {
      statusData = null;
    }
  }

  function _renderOfflineNoticeHtml() {
    if (statusData?.reachable) return "";
    return `
      <div class="vlm-offline-banner">
        <div>
          <strong>Local VLM is not running yet.</strong>
          <span>Start Ollama or configure your local 127.0.0.1 endpoint in Settings &rarr; AI.</span>
        </div>
        <div class="vlm-offline-banner-actions">
          <button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-retry-status">Retry Check</button>
          <button type="button" class="btn btn-primary btn-xs" id="btn-vlm-open-settings-ai">Open Settings &rarr; AI (Setup Local VLM)</button>
        </div>
      </div>
    `;
  }

  function closeModal() {
    modalState.open = false;
    _stopJobPolling();
    modalEl?.classList.add("hidden");
  }

  async function openCompare(paths, { onFocusWinner = null } = {}) {
    const clean = (Array.isArray(paths) ? paths : []).filter(Boolean).slice(0, 8);
    if (clean.length < 2) {
      showToast("Select 2–8 photos to compare with Local VLM.", "info");
      return;
    }
    modalState.open = true;
    modalState.mode = "compare";
    modalState.paths = clean;
    modalState.compareResult = null;
    modalState.compareBusy = false;
    modalState.compareSavingXmp = false;
    modalState.compareDirty = false;
    const savedSet = typeof getSavedWinnerPaths === "function" ? getSavedWinnerPaths() : new Set();
    modalState.compareMarkedWinners = new Set(clean.filter((p) => savedSet && savedSet.has(p)));
    modalState.onFocusWinner = onFocusWinner;
    modalEl?.classList.remove("hidden");
    await _ensureStatusForModal();
    _renderModal();
  }

  async function openCaption(paths) {
    const clean = (Array.isArray(paths) ? paths : []).filter(Boolean).slice(0, 20);
    if (!clean.length) {
      showToast("Select 1–20 photos to generate AI captions.", "info");
      return;
    }
    modalState.open = true;
    modalState.mode = "caption";
    modalState.paths = clean;
    modalState.job = null;
    modalState.error = "";
    modalState.captionSaving = false;
    modalEl?.classList.remove("hidden");
    await _ensureStatusForModal();
    if (statusData?.language === "en") modalState.captionLang = "en";
    else if (statusData?.language === "de") modalState.captionLang = "de";
    if (statusData?.job?.running || (statusData?.job?.kind === "caption" && Array.isArray(statusData?.job?.results) && statusData.job.results.length > 0)) {
      modalState.job = statusData.job;
    }
    _renderModal();
    if (modalState.job?.running) _startJobPolling();
  }

  async function openLogicalFilter(paths, { onSelectMatches = null, onOpenSurvey: onSurveyCb = null } = {}) {
    const clean = (Array.isArray(paths) ? paths : []).filter(Boolean).slice(0, 24);
    if (!clean.length) {
      showToast("No photos available to verify with Local VLM.", "info");
      return;
    }
    modalState.open = true;
    modalState.mode = "filter";
    modalState.paths = clean;
    modalState.job = null;
    modalState.error = "";
    modalState.onSelectMatches = onSelectMatches;
    modalState.onOpenSurveyOverride = onSurveyCb;
    modalEl?.classList.remove("hidden");
    await _ensureStatusForModal();
    if (statusData?.job?.running || (statusData?.job?.kind === "filter" && Array.isArray(statusData?.job?.results) && statusData.job.results.length > 0)) {
      modalState.job = statusData.job;
    }
    _renderModal();
    if (modalState.job?.running) _startJobPolling();
  }

  function _startJobPolling() {
    _stopJobPolling();
    jobPollTimer = setInterval(async () => {
      if (!modalState.open) {
        _stopJobPolling();
        return;
      }
      try {
        const st = await apiFetch("/api/vlm/job/status");
        modalState.job = st;
        _renderModal();
        if (!st?.running) {
          _stopJobPolling();
          if (st?.error) {
            showToast(`Local VLM job error: ${st.error}`, "error");
          } else if (st?.cancelled) {
            showToast("Local VLM job cancelled.", "info");
          }
        }
      } catch {
        _stopJobPolling();
      }
    }, 900);
  }

  function _renderModal() {
    if (!modalBodyEl) return;
    const reachable = Boolean(statusData?.reachable);
    const modelName = String(statusData?.model || "qwen2.5vl:3b");
    const offlineBanner = _renderOfflineNoticeHtml();

    if (modalState.mode === "compare") {
      if (modalTitleEl) modalTitleEl.textContent = "Local VLM Co-Pilot — Compare Photos";
      if (modalSubtitleEl) {
        modalSubtitleEl.textContent = `${modalState.paths.length} candidate photos · Model: ${modelName} (100% local)`;
      }

      const presetsHtml = COMPARE_PRESETS.map(
        (p) => `<button type="button" class="vlm-preset-chip" data-vlm-preset="${escapeHtml(p)}">${escapeHtml(p)}</button>`
      ).join("");

      let resultHtml = "";
      if (modalState.compareBusy) {
        resultHtml = `
          <div class="photobook-loading" role="status">
            <span class="autotag-spinner" aria-hidden="true"></span>
            <span>Asking ${escapeHtml(modelName)} to compare ${modalState.paths.length} photos locally&hellip;</span>
          </div>
        `;
      } else if (modalState.compareResult) {
        const res = modalState.compareResult;
        const ranking = Array.isArray(res.ranking) ? res.ranking : [];
        const aiWinnerPath = String(res.winner_path || "");
        const aiWinnerName = String(res.winner_name || getBasename(aiWinnerPath));
        const winnerTile = aiWinnerPath ? `/api/survey/tile?path=${encodeURIComponent(aiWinnerPath)}&size=240` : "";
        const markedSet = modalState.compareMarkedWinners;
        const markedCount = markedSet.size;
        const aiWinnerIsMarked = Boolean(aiWinnerPath && markedSet.has(aiWinnerPath));

        const rankRows = ranking
          .map((r) => {
            const p = String(r.path || "");
            const thumb = `/api/survey/tile?path=${encodeURIComponent(p)}&size=180`;
            const isAiPick = Boolean(r.is_winner || (aiWinnerPath && p === aiWinnerPath));
            const isMarked = markedSet.has(p);
            return `
              <div class="vlm-rank-row ${isMarked ? "is-winner" : ""} ${!isMarked && markedCount > 0 ? "is-unmarked" : ""}">
                <img class="vlm-rank-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(r.name || getBasename(p))}" data-vlm-thumb="1" />
                <div class="vlm-rank-info">
                  <div class="vlm-rank-head">
                    <strong>${isMarked ? "★ " : ""}${escapeHtml(r.name || getBasename(p))}</strong>
                    ${isAiPick ? `<span class="pill pill-sim" title="Recommended by Local VLM">AI Pick</span>` : ""}
                    <span class="pill ${isMarked ? "pill-best" : "pill-meta"}">Score ${Math.round(Number(r.score || 0))}</span>
                  </div>
                  <div class="vlm-rank-note">${escapeHtml(r.note || "")}</div>
                </div>
                <div class="vlm-rank-actions">
                  <button type="button"
                          class="btn btn-xs vlm-winner-toggle-btn ${isMarked ? "is-marked" : ""}"
                          data-vlm-toggle-winner="${escapeHtml(p)}"
                          aria-pressed="${isMarked ? "true" : "false"}"
                          title="${isMarked ? "Click to unmark as Winner" : "Click to mark as Winner"}">
                    ${isMarked ? "&#9733; Winner" : "&#9734; Mark Winner"}
                  </button>
                  ${
                    modalState.onFocusWinner
                      ? `<button type="button" class="btn btn-secondary btn-xs" data-vlm-focus-path="${escapeHtml(p)}">Focus</button>`
                      : ""
                  }
                </div>
              </div>
            `;
          })
          .join("");

        resultHtml = `
          <div class="vlm-winner-card ${aiWinnerIsMarked ? "is-marked" : ""}">
            ${winnerTile ? `<img class="vlm-winner-thumb" src="${escapeHtml(winnerTile)}" alt="${escapeHtml(aiWinnerName)}" data-vlm-thumb="1" />` : ""}
            <div class="vlm-winner-body">
              <div class="vlm-winner-head">
                <span class="pill pill-best">&#9733; AI Recommended Winner</span>
                <strong>${escapeHtml(aiWinnerName)}</strong>
              </div>
              <p class="vlm-winner-summary">${escapeHtml(res.summary || "")}</p>
              <div class="vlm-winner-card-actions">
                ${
                  aiWinnerPath
                    ? `<button type="button" class="btn btn-xs vlm-winner-toggle-btn ${aiWinnerIsMarked ? "is-marked" : ""}" data-vlm-toggle-winner="${escapeHtml(aiWinnerPath)}" aria-pressed="${aiWinnerIsMarked ? "true" : "false"}">${aiWinnerIsMarked ? "&#9733; Marked as Winner" : "&#9734; Mark as Winner"}</button>`
                    : ""
                }
                ${
                  modalState.onFocusWinner && aiWinnerPath
                    ? `<button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-focus-winner" data-vlm-focus-path="${escapeHtml(aiWinnerPath)}">Focus Winner</button>`
                    : ""
                }
              </div>
            </div>
          </div>
          <div class="vlm-rank-list">${rankRows}</div>
          <div class="vlm-compare-footer">
            <div class="vlm-compare-footer-left">
              <span class="vlm-compare-mark-count">${markedCount} ${markedCount === 1 ? "Winner" : "Winners"} marked${modalState.compareDirty ? " &middot; unsaved" : ""}</span>
              <label class="vlm-compare-dim-toggle" for="chk-vlm-dim-losers">
                <input type="checkbox" id="chk-vlm-dim-losers" class="file-checkbox" ${modalState.compareDimNonWinners ? "checked" : ""} />
                <span>Dim non-winners</span>
              </label>
            </div>
            <div class="vlm-compare-footer-actions">
              <button type="button" class="btn btn-secondary btn-sm" id="btn-vlm-save-winners-xmp" ${markedCount === 0 || modalState.compareSavingXmp ? "disabled" : ""} title="Write 5★ + Green to marked winners as non-destructive .xmp sidecars (Ctrl+Z Undo)">${modalState.compareSavingXmp ? "Saving .xmp…" : "Save to .xmp (5★)"}</button>
              <button type="button" class="btn btn-primary btn-sm" id="btn-vlm-save-winners" title="Save marked winner(s) in Session &amp; Library (persists across restarts)">Save Markers</button>
            </div>
          </div>
        `;
      }

      modalBodyEl.innerHTML = `
        ${offlineBanner}
        <div class="vlm-prompt-box">
          <div class="vlm-presets-row">${presetsHtml}</div>
          <div class="vlm-prompt-row">
            <input type="text" class="input-text" id="input-vlm-compare-q" value="${escapeHtml(modalState.compareQuestion)}" placeholder="Ask which photo is best and why..." />
            <button type="button" class="btn btn-primary btn-sm" id="btn-vlm-run-compare" ${!reachable || modalState.compareBusy ? "disabled" : ""}>${modalState.compareBusy ? "Analyzing…" : "Ask Local VLM"}</button>
          </div>
        </div>
        ${resultHtml}
      `;
      _bindCompareModalEvents();
      _attachImgFallbacks(modalBodyEl);
      return;
    }

    if (modalState.mode === "caption") {
      if (modalTitleEl) modalTitleEl.textContent = "Local VLM Co-Pilot — AI Captions (.xmp)";
      if (modalSubtitleEl) {
        modalSubtitleEl.textContent = `${modalState.paths.length} photo(s) · Model: ${modelName} · Non-destructive XMP sidecars (Ctrl+Z Undo)`;
      }

      const job = modalState.job;
      const running = Boolean(job?.running);
      const results = Array.isArray(job?.results) ? job.results : [];
      const proc = Number(job?.processed || 0);
      const tot = Number(job?.total || modalState.paths.length);
      const pct = tot > 0 ? Math.min(100, Math.round((proc / tot) * 100)) : 0;

      const progressHtml = running
        ? `
          <div class="vlm-pull-progress-box" role="status">
            <div class="vlm-pull-progress-meta">
              <span>Generating captions locally: ${proc} / ${tot} (${pct}%)</span>
              <button type="button" class="btn btn-danger-soft btn-xs" id="btn-vlm-job-cancel">Cancel</button>
            </div>
            <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
          </div>
        `
        : "";

      let tableHtml = "";
      if (results.length > 0) {
        const rows = results
          .map((r, idx) => {
            const p = String(r.path || "");
            const thumb = `/api/survey/tile?path=${encodeURIComponent(p)}&size=140`;
            const ok = r.ok !== false;
            const isChecked = r._checked !== undefined ? Boolean(r._checked) : ok;
            const rowTags = Array.isArray(r.tags) ? r.tags : [];
            const excludedSet = r._excludedTags instanceof Set ? r._excludedTags : new Set();
            const tagPillsHtml = rowTags
              .map((t) => {
                const active = !excludedSet.has(t);
                return `<button type="button" class="vlm-winner-toggle-btn ${active ? "is-marked" : ""}" style="padding:1px 7px;border-radius:99px;font-size:10.5px;cursor:pointer;${active ? "" : "opacity:0.55;text-decoration:line-through;"}" data-cap-tag-toggle="${idx}" data-cap-tag-val="${escapeHtml(t)}" aria-pressed="${active ? "true" : "false"}" title="${active ? "Click to exclude tag" : "Click to include tag"}">${escapeHtml(t)} <span aria-hidden="true">${active ? "&times;" : "+"}</span></button>`;
              })
              .join("");
            return `
              <tr class="vlm-caption-row" data-cap-idx="${idx}">
                <td><input type="checkbox" class="file-checkbox vlm-cap-chk" data-cap-chk="${idx}" ${isChecked ? "checked" : ""} /></td>
                <td><img class="vlm-cap-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(r.name || getBasename(p))}" data-vlm-thumb="1" /></td>
                <td class="vlm-cap-file" title="${escapeHtml(p)}">${escapeHtml(r.name || getBasename(p))}</td>
                <td><input type="text" class="input-text input-compact vlm-cap-title" data-cap-title="${idx}" value="${escapeHtml(r.title || "")}" placeholder="dc:title..." /></td>
                <td><textarea class="input-text input-compact vlm-cap-desc" data-cap-desc="${idx}" rows="2" placeholder="dc:description...">${escapeHtml(r.description || r.error || "")}</textarea></td>
                <td class="vlm-cap-tags-cell" style="min-width:170px;">
                  <div class="vlm-model-tags" style="margin-bottom:4px;">${tagPillsHtml}</div>
                  <div class="vlm-custom-pull-row" style="gap:4px;">
                    <input type="text" class="input-text input-compact vlm-cap-tag-input" data-cap-tag-input="${idx}" placeholder="+ tag" maxlength="32" autocomplete="off" spellcheck="false" style="min-width:70px;font-size:11px;padding:2px 6px;" />
                    <button type="button" class="btn btn-secondary btn-xs" data-cap-tag-add="${idx}">Add</button>
                  </div>
                </td>
              </tr>
            `;
          })
          .join("");
        tableHtml = `
          <div class="vlm-caption-table-wrap">
            <table class="vlm-caption-table">
              <thead>
                <tr>
                  <th></th>
                  <th>Preview</th>
                  <th>File</th>
                  <th>Title (dc:title)</th>
                  <th>Description (dc:description)</th>
                  <th>Tags (dc:subject)</th>
                </tr>
              </thead>
              <tbody>${rows}</tbody>
            </table>
          </div>
          <div class="vlm-caption-footer">
            <button type="button" class="btn btn-primary btn-sm" id="btn-vlm-save-captions" ${running || modalState.captionSaving ? "disabled" : ""}>${modalState.captionSaving ? "Saving…" : "Save Checked to .xmp (Ctrl+Z Undo)"}</button>
          </div>
        `;
      }

      modalBodyEl.innerHTML = `
        ${offlineBanner}
        <div class="vlm-caption-controls">
          <select class="input-select select-compact" id="select-vlm-cap-lang" aria-label="Caption Language">
            <option value="de" ${modalState.captionLang === "de" ? "selected" : ""}>Deutsch</option>
            <option value="en" ${modalState.captionLang === "en" ? "selected" : ""}>English</option>
          </select>
          <select class="input-select select-compact" id="select-vlm-cap-style" aria-label="Caption Style">
            <option value="concise" ${modalState.captionStyle === "concise" ? "selected" : ""}>Concise</option>
            <option value="detailed" ${modalState.captionStyle === "detailed" ? "selected" : ""}>Detailed</option>
          </select>
          <label class="settings-toggle-row" for="vlm-cap-include-tags" style="margin-left:auto;">
            <input type="checkbox" id="vlm-cap-include-tags" class="file-checkbox" ${modalState.captionIncludeTags ? "checked" : ""} />
            <span>Also suggest XMP Tags</span>
          </label>
          <button type="button" class="btn btn-primary btn-sm" id="btn-vlm-run-caption" ${!reachable || running ? "disabled" : ""}>${running ? "Generating…" : "Generate Captions"}</button>
        </div>
        ${progressHtml}
        ${tableHtml}
      `;
      _bindCaptionModalEvents();
      _attachImgFallbacks(modalBodyEl);
      return;
    }

    // Logical Filter mode
    if (modalTitleEl) modalTitleEl.textContent = "Local VLM Co-Pilot — Logical Filter";
    if (modalSubtitleEl) {
      modalSubtitleEl.textContent = `${modalState.paths.length} Library candidate(s) · Model: ${modelName} · Verify complex AND/NOT conditions`;
    }
    const job = modalState.job;
    const running = Boolean(job?.running);
    const results = Array.isArray(job?.results) ? job.results : [];
    const proc = Number(job?.processed || 0);
    const tot = Number(job?.total || modalState.paths.length);
    const pct = tot > 0 ? Math.min(100, Math.round((proc / tot) * 100)) : 0;

    const filterPresetsHtml = FILTER_PRESETS.map(
      (p) => `<button type="button" class="vlm-preset-chip" data-vlm-filter-preset="${escapeHtml(p)}">${escapeHtml(p)}</button>`
    ).join("");

    const progressHtml = running
      ? `
        <div class="vlm-pull-progress-box" role="status">
          <div class="vlm-pull-progress-meta">
            <span>Verifying condition locally: ${proc} / ${tot} (${pct}%)</span>
            <button type="button" class="btn btn-danger-soft btn-xs" id="btn-vlm-job-cancel">Cancel</button>
          </div>
          <div class="progress-track"><div class="progress-fill" style="width:${pct}%"></div></div>
        </div>
      `
      : "";

    let filterResHtml = "";
    if (results.length > 0) {
      const matched = results.filter((r) => Boolean(r.match));
      const rejected = results.filter((r) => !r.match);
      const renderCards = (list, isMatch) =>
        list
          .map((r) => {
            const p = String(r.path || "");
            const thumb = `/api/survey/tile?path=${encodeURIComponent(p)}&size=180`;
            const confPct = Math.round(Number(r.confidence || 0) * 100);
            return `
              <div class="vlm-filter-card ${isMatch ? "is-match" : "is-rejected"}">
                <img class="vlm-filter-thumb" src="${escapeHtml(thumb)}" alt="${escapeHtml(r.name || getBasename(p))}" data-vlm-thumb="1" />
                <div class="vlm-filter-info">
                  <div class="vlm-filter-head">
                    <strong>${escapeHtml(r.name || getBasename(p))}</strong>
                    <span class="pill ${isMatch ? "pill-best" : "pill-meta"}">${isMatch ? "Match" : "No"}${confPct > 0 ? ` · ${confPct}%` : ""}</span>
                  </div>
                  <div class="vlm-filter-reason">${escapeHtml(r.reason || r.error || "")}</div>
                </div>
              </div>
            `;
          })
          .join("");

      filterResHtml = `
        <div class="vlm-filter-summary-bar">
          <span><strong>${matched.length}</strong> match${matched.length === 1 ? "" : "es"} &middot; ${rejected.length} filtered out</span>
          <div class="toolbar-group">
            <button type="button" class="btn btn-secondary btn-xs" id="btn-vlm-select-matches" ${matched.length === 0 ? "disabled" : ""}>Select Matches in Library</button>
            <button type="button" class="btn btn-primary btn-xs" id="btn-vlm-survey-matches" ${matched.length === 0 ? "disabled" : ""}>Open Matches in Survey</button>
          </div>
        </div>
        ${matched.length ? `<div class="vlm-filter-section-title">Matches (${matched.length})</div><div class="vlm-filter-grid">${renderCards(matched, true)}</div>` : ""}
        ${rejected.length ? `<div class="vlm-filter-section-title">Filtered Out (${rejected.length})</div><div class="vlm-filter-grid">${renderCards(rejected, false)}</div>` : ""}
      `;
    }

    const errorBanner = modalState.error
      ? `<div class="vlm-offline-banner" role="alert"><span><strong>Error:</strong> ${escapeHtml(modalState.error)}</span></div>`
      : "";

    modalBodyEl.innerHTML = `
      ${offlineBanner}
      ${errorBanner}
      <div class="vlm-prompt-box">
        <div class="vlm-presets-row">${filterPresetsHtml}</div>
        <div class="vlm-prompt-row">
          <input type="text" class="input-text" id="input-vlm-filter-cond" value="${escapeHtml(modalState.filterCondition)}" placeholder="Describe exact condition (e.g. Person smiling with mountain, no car)..." />
          <button type="button" class="btn btn-primary btn-sm" id="btn-vlm-run-filter" ${!reachable || running ? "disabled" : ""}>${running ? "Verifying…" : "Verify with Local VLM"}</button>
        </div>
      </div>
      ${progressHtml}
      ${filterResHtml}
    `;
    _bindFilterModalEvents();
    _attachImgFallbacks(modalBodyEl);
  }

  function _bindCommonModalEvents() {
    modalBodyEl?.querySelector("#btn-vlm-retry-status")?.addEventListener("click", async () => {
      await _ensureStatusForModal();
      _renderModal();
      showToast(
        statusData?.reachable
          ? "Local VLM connected and ready."
          : "Local VLM is still unreachable at the configured 127.0.0.1 endpoint.",
        statusData?.reachable ? "success" : "info"
      );
    });
    modalBodyEl?.querySelector("#btn-vlm-open-settings-ai")?.addEventListener("click", () => {
      closeModal();
      onOpenSettingsAi?.();
    });
    modalBodyEl?.querySelector("#btn-vlm-job-cancel")?.addEventListener("click", async () => {
      try {
        await apiFetch("/api/vlm/job/cancel", { method: "POST", body: {} });
        showToast("Cancelling Local VLM job…", "info");
      } catch (err) {
        showToast(`Cancel failed: ${err.message}`, "error");
      }
    });
  }

  function _bindCompareModalEvents() {
    _bindCommonModalEvents();
    const inp = modalBodyEl?.querySelector("#input-vlm-compare-q");
    inp?.addEventListener("input", () => {
      modalState.compareQuestion = inp.value;
    });
    inp?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        modalBodyEl?.querySelector("#btn-vlm-run-compare")?.click();
      }
    });
    modalBodyEl?.querySelectorAll("[data-vlm-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        modalState.compareQuestion = btn.dataset.vlmPreset || "";
        if (inp) inp.value = modalState.compareQuestion;
      });
    });
    modalBodyEl?.querySelector("#btn-vlm-run-compare")?.addEventListener("click", async () => {
      if (modalState.compareBusy) return;
      const q = String(inp?.value || modalState.compareQuestion || "").trim();
      if (!q) {
        showToast("Enter a comparison question first.", "warning");
        inp?.focus();
        return;
      }
      modalState.compareQuestion = q;
      modalState.compareBusy = true;
      modalState.compareResult = null;
      _renderModal();
      try {
        const res = await apiFetch("/api/vlm/compare", {
          method: "POST",
          body: { paths: modalState.paths, question: q },
        });
        modalState.compareResult = res;
        // Pre-mark VLM's recommended winner so user can immediately confirm, toggle, or save
        modalState.compareMarkedWinners = new Set();
        if (res?.winner_path) {
          modalState.compareMarkedWinners.add(String(res.winner_path));
        }
        modalState.compareDirty = true;
      } catch (err) {
        showToast(`Local VLM compare failed: ${err.message}`, "error");
      } finally {
        modalState.compareBusy = false;
        _renderModal();
      }
    });
    modalBodyEl?.querySelectorAll("[data-vlm-toggle-winner]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = btn.dataset.vlmToggleWinner;
        if (!p) return;
        if (modalState.compareMarkedWinners.has(p)) {
          modalState.compareMarkedWinners.delete(p);
        } else {
          modalState.compareMarkedWinners.add(p);
        }
        modalState.compareDirty = true;
        _renderModal();
      });
    });
    modalBodyEl?.querySelector("#chk-vlm-dim-losers")?.addEventListener("change", (e) => {
      modalState.compareDimNonWinners = Boolean(e.target.checked);
    });
    modalBodyEl?.querySelector("#btn-vlm-save-winners")?.addEventListener("click", () => {
      const winnerPaths = [...modalState.compareMarkedWinners];
      const candidatePaths = [...modalState.paths];
      onSaveCompareWinners?.({
        winnerPaths,
        candidatePaths,
        dimOthers: modalState.compareDimNonWinners,
      });
      modalState.compareDirty = false;
      _renderModal();
    });
    modalBodyEl?.querySelector("#btn-vlm-save-winners-xmp")?.addEventListener("click", async () => {
      const winnerPaths = [...modalState.compareMarkedWinners];
      if (!winnerPaths.length || modalState.compareSavingXmp) return;
      modalState.compareSavingXmp = true;
      _renderModal();
      try {
        const lastRes = await apiFetch("/api/xmp/metadata", {
          method: "POST",
          body: {
            paths: winnerPaths,
            rating: 5,
            label: "Green",
          },
        });
        onUndoRedoUpdate?.(lastRes);
        onSaveCompareWinners?.({
          winnerPaths,
          candidatePaths: [...modalState.paths],
          dimOthers: modalState.compareDimNonWinners,
          silent: true,
        });
        modalState.compareDirty = false;
        await onRefreshAfterXmp?.();
        showToast(
          `Saved ${winnerPaths.length} ★ Winner${winnerPaths.length === 1 ? "" : "s"} (5★ + Green) to .xmp sidecar (Ctrl+Z Undo).`,
          "success"
        );
      } catch (err) {
        showToast(`Failed to save winners to .xmp: ${err.message}`, "error");
      } finally {
        modalState.compareSavingXmp = false;
        _renderModal();
      }
    });
    modalBodyEl?.querySelectorAll("[data-vlm-focus-path]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const p = btn.dataset.vlmFocusPath;
        if (p) {
          closeModal();
          modalState.onFocusWinner?.(p);
        }
      });
    });
  }

  function _bindCaptionModalEvents() {
    _bindCommonModalEvents();
    const langSel = modalBodyEl?.querySelector("#select-vlm-cap-lang");
    const styleSel = modalBodyEl?.querySelector("#select-vlm-cap-style");
    const chkIncludeTags = modalBodyEl?.querySelector("#vlm-cap-include-tags");
    langSel?.addEventListener("change", () => {
      modalState.captionLang = langSel.value;
    });
    styleSel?.addEventListener("change", () => {
      modalState.captionStyle = styleSel.value;
    });
    chkIncludeTags?.addEventListener("change", () => {
      modalState.captionIncludeTags = Boolean(chkIncludeTags.checked);
    });

    const results = Array.isArray(modalState.job?.results) ? modalState.job.results : [];
    modalBodyEl?.querySelectorAll("[data-cap-chk]").forEach((chk) => {
      chk.addEventListener("change", () => {
        const idx = Number(chk.dataset.capChk);
        if (results[idx]) results[idx]._checked = Boolean(chk.checked);
      });
    });
    modalBodyEl?.querySelectorAll("[data-cap-title]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const idx = Number(inp.dataset.capTitle);
        if (results[idx]) results[idx].title = inp.value;
      });
    });
    modalBodyEl?.querySelectorAll("[data-cap-desc]").forEach((ta) => {
      ta.addEventListener("input", () => {
        const idx = Number(ta.dataset.capDesc);
        if (results[idx]) results[idx].description = ta.value;
      });
    });
    modalBodyEl?.querySelectorAll("[data-cap-tag-toggle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.capTagToggle);
        const tagVal = btn.dataset.capTagVal;
        const row = results[idx];
        if (!row || !tagVal) return;
        if (!(row._excludedTags instanceof Set)) row._excludedTags = new Set();
        if (row._excludedTags.has(tagVal)) {
          row._excludedTags.delete(tagVal);
        } else {
          row._excludedTags.add(tagVal);
        }
        _renderModal();
      });
    });
    const _addTagForRow = (idx) => {
      const row = results[idx];
      const inp = modalBodyEl?.querySelector(`[data-cap-tag-input="${idx}"]`);
      if (!row || !inp) return;
      const cleanTag = String(inp.value || "")
        .trim()
        .replace(/^#+/, "")
        .trim()
        .toLowerCase()
        .replace(/\s+/g, " ");
      if (!cleanTag) return;
      if (cleanTag.length < 2 || cleanTag.length > 32) {
        showToast("Tag must be 2–32 characters.", "warning");
        inp.focus();
        return;
      }
      if (!Array.isArray(row.tags)) row.tags = [];
      if (!row.tags.includes(cleanTag)) {
        row.tags.push(cleanTag);
      }
      if (row._excludedTags instanceof Set) {
        row._excludedTags.delete(cleanTag);
      }
      inp.value = "";
      _renderModal();
    };
    modalBodyEl?.querySelectorAll("[data-cap-tag-add]").forEach((btn) => {
      btn.addEventListener("click", () => {
        _addTagForRow(Number(btn.dataset.capTagAdd));
      });
    });
    modalBodyEl?.querySelectorAll("[data-cap-tag-input]").forEach((inp) => {
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          _addTagForRow(Number(inp.dataset.capTagInput));
        }
      });
    });

    modalBodyEl?.querySelector("#btn-vlm-run-caption")?.addEventListener("click", async () => {
      try {
        const includeTags = chkIncludeTags ? Boolean(chkIncludeTags.checked) : Boolean(modalState.captionIncludeTags);
        modalState.captionIncludeTags = includeTags;
        await apiFetch("/api/vlm/caption", {
          method: "POST",
          body: {
            paths: modalState.paths,
            language: modalState.captionLang,
            style: modalState.captionStyle,
            include_tags: includeTags,
          },
        });
        modalState.job = { running: true, kind: "caption", processed: 0, total: modalState.paths.length, results: [] };
        _renderModal();
        _startJobPolling();
      } catch (err) {
        const msg = String(err?.message || err || "Unknown error");
        if (msg.toLowerCase().includes("already running")) {
          try {
            const liveJob = await apiFetch("/api/vlm/job/status");
            modalState.job = liveJob;
            modalState.error = "";
            _renderModal();
            if (liveJob?.running) _startJobPolling();
            showToast("Attached to currently running Local VLM job (click Cancel to stop it).", "info");
            return;
          } catch {
            // fall through
          }
        }
        showToast(`Caption generation failed: ${msg}`, "error");
      }
    });
    modalBodyEl?.querySelector("#btn-vlm-save-captions")?.addEventListener("click", async () => {
      const curResults = Array.isArray(modalState.job?.results) ? modalState.job.results : [];
      const toSave = [];
      curResults.forEach((r, idx) => {
        const chk = modalBodyEl.querySelector(`[data-cap-chk="${idx}"]`);
        if (!chk?.checked) return;
        const title = String(modalBodyEl.querySelector(`[data-cap-title="${idx}"]`)?.value || "").trim();
        const description = String(modalBodyEl.querySelector(`[data-cap-desc="${idx}"]`)?.value || "").trim();
        const excluded = r?._excludedTags instanceof Set ? r._excludedTags : new Set();
        const tags = (Array.isArray(r?.tags) ? r.tags : []).filter((t) => t && !excluded.has(t));
        if (r?.path && (title || description || tags.length > 0)) {
          toSave.push({
            path: r.path,
            title: title || null,
            description: description || null,
            tags,
          });
        }
      });
      if (!toSave.length) {
        showToast("No checked captions or tags to save.", "info");
        return;
      }
      modalState.captionSaving = true;
      _renderModal();
      try {
        const res = await apiFetch("/api/xmp/enrich", {
          method: "POST",
          body: { items: toSave },
        });
        if (res) onUndoRedoUpdate?.(res);
        const savedCount = Number(res?.updated_count ?? res?.updated ?? toSave.length);
        showToast(`Saved AI captions & tags to ${savedCount} .xmp sidecar(s) (Ctrl+Z to undo).`, "success");
        const savedPaths = toSave.map((it) => it.path).filter(Boolean);
        await onRefreshAfterXmp?.(savedPaths);
        closeModal();
      } catch (err) {
        showToast(`Failed saving captions: ${err.message}`, "error");
      } finally {
        modalState.captionSaving = false;
        if (modalState.open) _renderModal();
      }
    });
  }

  function _bindFilterModalEvents() {
    _bindCommonModalEvents();
    const inp = modalBodyEl?.querySelector("#input-vlm-filter-cond");
    inp?.addEventListener("input", () => {
      modalState.filterCondition = inp.value;
    });
    inp?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        modalBodyEl?.querySelector("#btn-vlm-run-filter")?.click();
      }
    });
    modalBodyEl?.querySelectorAll("[data-vlm-filter-preset]").forEach((btn) => {
      btn.addEventListener("click", () => {
        modalState.filterCondition = btn.dataset.vlmFilterPreset || "";
        if (inp) inp.value = modalState.filterCondition;
      });
    });
    modalBodyEl?.querySelector("#btn-vlm-run-filter")?.addEventListener("click", async () => {
      const cond = String(inp?.value || modalState.filterCondition || "").trim();
      if (!cond) {
        showToast("Enter a logical condition first.", "warning");
        inp?.focus();
        return;
      }
      modalState.filterCondition = cond;
      modalState.error = "";
      try {
        await apiFetch("/api/vlm/filter", {
          method: "POST",
          body: { paths: modalState.paths, condition: cond },
        });
        modalState.job = { running: true, kind: "filter", processed: 0, total: modalState.paths.length, results: [] };
        _renderModal();
        _startJobPolling();
      } catch (err) {
        const msg = String(err?.message || err || "Unknown error");
        if (msg.toLowerCase().includes("already running")) {
          try {
            const liveJob = await apiFetch("/api/vlm/job/status");
            modalState.job = liveJob;
            modalState.error = "";
            _renderModal();
            if (liveJob?.running) _startJobPolling();
            showToast("Attached to currently running Local VLM job (click Cancel to stop it).", "info");
            return;
          } catch {
            // fall through
          }
        }
        modalState.error = msg;
        _renderModal();
        showToast(`Logical filter failed: ${modalState.error}`, "error");
      }
    });
    modalBodyEl?.querySelector("#btn-vlm-select-matches")?.addEventListener("click", () => {
      const matchedPaths = (modalState.job?.results || []).filter((r) => r?.match && r?.path).map((r) => r.path);
      if (matchedPaths.length) {
        closeModal();
        (modalState.onSelectMatches || onSelectLibraryMatches)?.(matchedPaths);
      }
    });
    modalBodyEl?.querySelector("#btn-vlm-survey-matches")?.addEventListener("click", () => {
      const matchedPaths = (modalState.job?.results || []).filter((r) => r?.match && r?.path).map((r) => r.path);
      if (matchedPaths.length) {
        closeModal();
        (modalState.onOpenSurveyOverride || onOpenSurvey)?.(matchedPaths, `VLM Matches (${matchedPaths.length})`);
      }
    });
  }

  modalCloseXEl?.addEventListener("click", closeModal);
  modalCloseEl?.addEventListener("click", closeModal);
  modalEl?.addEventListener("click", (e) => {
    if (e.target === modalEl) closeModal();
  });

  return {
    loadSettingsPanel,
    openCompare,
    openCaption,
    openLogicalFilter,
    closeModal,
  };
}
