/**
 * GlassBox Photo — Diagnostics, About/Licenses, Update Checker & Scan Profiles Controller (extracted from web_ui/app.js in v9.14.29)
 * Zero-Build Vanilla ES Module — Strict CSP compliant.
 */
import {
  apiFetch,
  escapeHtml,
  formatBytes,
  formatVersionBadge,
  showToast,
  writeTextToClipboard,
} from "/static/utils.js";

export function createSettingsController({
  state,
  el,
  defaultGithubReleasesUrl,
  fallbackThirdPartyLicenses,
  getActiveAiModelLabel,
  hideContextMenu,
  closeSettingsPopover,
  closeCommandPalette,
  closeShortcutsModal,
  updateEmptyStateActions,
  renderFolders,
  updateModeUI,
  updateAiModelInlineUI,
  showConfirmModal,
}) {
  let aboutRequestSeq = 0;

  // -- Diagnostics & About / Third-Party Licenses ---------------------------

  function resolveBuildMode(data) {
    if (typeof data?.build_mode === "string" && data.build_mode.trim()) {
      return data.build_mode.trim();
    }
    if (typeof data?.frozen === "boolean") {
      return data.frozen ? "Frozen .exe" : "Source";
    }
    if (typeof data?.is_frozen === "boolean") {
      return data.is_frozen ? "Frozen .exe" : "Source";
    }
    return "Source";
  }

  function buildDiagnosticsFallbackText(data) {
    const ver = formatVersionBadge(data?.app_version || data?.version || "8.9.1");
    const buildMode = resolveBuildMode(data);
    const py = data?.python_version || data?.python || "Unknown";
    const osLabel = data?.os || data?.platform || data?.os_info || "Unknown";
    return `GlassBox Photo ${ver} (${buildMode})\nPython: ${py}\nOS: ${osLabel}`;
  }

  async function copyDiagnostics() {
    try {
      const data = await apiFetch("/api/diagnostics");
      const text = typeof data?.text === "string" && data.text.trim()
        ? data.text
        : buildDiagnosticsFallbackText(data);
      const copied = await writeTextToClipboard(text);
      if (copied) {
        showToast("Diagnostics copied to clipboard", "success");
      } else {
        showToast("Failed to copy diagnostics to clipboard.", "error");
      }
    } catch (err) {
      showToast(`Failed to copy diagnostics: ${err.message}`, "error");
    }
  }

  function renderAboutLicenses(licenses) {
    if (!el.aboutLicensesList) return;
    const rows = Array.isArray(licenses) && licenses.length
      ? licenses
      : fallbackThirdPartyLicenses;
    const frag = document.createDocumentFragment();
    for (const item of rows) {
      const tr = document.createElement("tr");
      const tdName = document.createElement("td");
      tdName.className = "about-license-name";
      tdName.textContent = String(item?.name || item?.component || "Unknown");

      const tdLic = document.createElement("td");
      const badge = document.createElement("span");
      badge.className = "about-license-spdx";
      badge.textContent = String(item?.license || item?.spdx || "See NOTICE");
      tdLic.appendChild(badge);

      tr.appendChild(tdName);
      tr.appendChild(tdLic);
      frag.appendChild(tr);
    }
    el.aboutLicensesList.replaceChildren(frag);
  }

  function renderAboutPills(pills) {
    if (!el.aboutEnginesPills) return;
    const frag = document.createDocumentFragment();
    for (const pill of pills) {
      const span = document.createElement("span");
      span.className = `about-pill${pill.tone ? ` is-${pill.tone}` : ""}`;
      const lbl = document.createElement("span");
      lbl.className = "about-pill-label";
      lbl.textContent = `${pill.label}:`;
      const val = document.createElement("span");
      val.className = "about-pill-value";
      val.textContent = String(pill.value);
      span.appendChild(lbl);
      span.appendChild(val);
      frag.appendChild(span);
    }
    el.aboutEnginesPills.replaceChildren(frag);
  }

  function extractAboutPills(data) {
    const engines = data?.engines && typeof data.engines === "object" ? data.engines : {};
    const ai = data?.ai && typeof data.ai === "object" ? data.ai : {};
    const storage = data?.storage && typeof data.storage === "object" ? data.storage : {};
    const cache = data?.cache && typeof data.cache === "object" ? data.cache : {};
    const vault = data?.vault && typeof data.vault === "object" ? data.vault : {};

    // HEIC
    const heicRaw = engines.heic ?? data?.heic_supported ?? data?.heic;
    const heicOk = typeof heicRaw === "object" && heicRaw !== null
      ? Boolean(heicRaw.available ?? heicRaw.supported ?? heicRaw.enabled)
      : typeof heicRaw === "boolean"
        ? heicRaw
        : Boolean(heicRaw && String(heicRaw).toLowerCase() !== "unavailable");
    const heicText = typeof heicRaw === "string" && heicRaw.trim()
      ? heicRaw.trim()
      : (heicOk ? "Ready" : "Unavailable");

    // RAW
    const rawObj = engines.raw ?? data?.raw;
    const rawCount = Array.isArray(engines.raw_extensions)
      ? engines.raw_extensions.length
      : typeof rawObj === "object" && rawObj !== null
        ? Number(rawObj.formats_count ?? rawObj.format_count ?? rawObj.count ?? (Array.isArray(rawObj.formats) ? rawObj.formats.length : 0))
        : typeof data?.raw_formats_count === "number"
          ? data.raw_formats_count
          : Array.isArray(data?.raw_formats)
            ? data.raw_formats.length
            : typeof data?.raw_formats === "number"
              ? data.raw_formats
              : 0;
    const rawOk = typeof rawObj === "object" && rawObj !== null
      ? Boolean(rawObj.available ?? rawObj.supported ?? rawCount > 0)
      : typeof data?.raw_supported === "boolean"
        ? data.raw_supported
        : rawCount > 0 || Boolean(rawObj);
    const rawText = rawOk
      ? (rawCount > 0 ? `${rawCount} formats` : "Ready")
      : "Unavailable";

    // Video
    const vidRaw = engines.video ?? data?.video_backend ?? data?.video;
    let videoOk = state.videoSupported;
    let videoText = state.videoBackend ? (state.videoBackend.toLowerCase() === "pyav" ? "PyAV" : state.videoBackend) : (state.videoSupported ? "Ready" : "Unavailable");
    if (typeof vidRaw === "object" && vidRaw !== null) {
      videoOk = Boolean(vidRaw.available ?? vidRaw.supported ?? vidRaw.backend);
      videoText = videoOk ? String(vidRaw.backend || "PyAV") : "Unavailable";
    } else if (typeof vidRaw === "string" && vidRaw.trim()) {
      videoOk = vidRaw.toLowerCase() !== "unavailable" && vidRaw.toLowerCase() !== "none";
      videoText = vidRaw.toLowerCase() === "pyav" ? "PyAV" : vidRaw.trim();
    } else if (typeof data?.video_supported === "boolean") {
      videoOk = data.video_supported;
      videoText = videoOk ? (data.video_backend || "PyAV") : "Unavailable";
    }

    // Audio
    const audRaw = engines.audio ?? data?.audio_backend ?? data?.audio;
    let audioOk = state.audioSupported;
    let audioText = state.audioBackend ? (state.audioBackend.toLowerCase() === "pyav" ? "PyAV" : state.audioBackend) : (state.audioSupported ? "Ready" : "Unavailable");
    if (typeof audRaw === "object" && audRaw !== null) {
      audioOk = Boolean(audRaw.available ?? audRaw.supported ?? audRaw.backend);
      audioText = audioOk ? String(audRaw.backend || "Ready") : "Unavailable";
    } else if (typeof audRaw === "string" && audRaw.trim()) {
      audioOk = audRaw.toLowerCase() !== "unavailable" && audRaw.toLowerCase() !== "none";
      audioText = audRaw.toLowerCase() === "pyav" ? "PyAV" : audRaw.trim();
    } else if (typeof data?.audio_supported === "boolean") {
      audioOk = data.audio_supported;
      audioText = audioOk ? (data.audio_backend || "Ready") : "Unavailable";
    }

    // AI Runtime
    const providerRaw = String(
      engines.active_provider ||
      ai.active_provider ||
      ai.runtime ||
      engines.ai_runtime ||
      data?.ai_runtime ||
      data?.active_provider ||
      state.activeProvider ||
      "CPU"
    );
    const isDirectMl = /dml|directml/i.test(providerRaw);
    const aiRuntimeText = isDirectMl
      ? "DirectML"
      : (/cpu/i.test(providerRaw) ? "CPU" : providerRaw.replace(/ExecutionProvider$/i, ""));

    // Active Model
    const activeModelText = String(
      ai.active_model_label ||
      ai.active_model ||
      engines.active_model ||
      data?.active_model ||
      getActiveAiModelLabel() ||
      "None"
    );

    // Cache
    const cacheDbMb = typeof storage.cache_db_mb === "number" && Number.isFinite(storage.cache_db_mb)
      ? storage.cache_db_mb
      : null;
    const cacheBytes = cacheDbMb !== null
      ? Math.round(cacheDbMb * 1024 * 1024)
      : Number(cache.size_bytes ?? data?.cache_size_bytes ?? 0);
    const cacheEntries = storage.cache_entries ?? cache.entry_count ?? cache.entries ?? data?.cache_entries;
    const cacheDisabled = cache.enabled === false;
    const cacheSizeLabel = cacheDbMb !== null && cacheDbMb >= 0.01
      ? `${cacheDbMb.toFixed(2)} MB`
      : formatBytes(cacheBytes);
    const cacheText = cacheDisabled
      ? "Disabled"
      : (typeof cacheEntries === "number" && Number.isFinite(cacheEntries)
        ? `${cacheSizeLabel} (${cacheEntries.toLocaleString()})`
        : cacheSizeLabel);

    // Vault
    const vaultCount = Number(
      storage.vault_count ?? vault.count ?? vault.file_count ?? data?.vault_count ?? state.vaultTotalCount ?? 0
    );
    const vaultBytes = Number(
      storage.vault_bytes ?? vault.size_bytes ?? vault.total_bytes ?? data?.vault_size_bytes ?? state.vaultTotalBytes ?? 0
    );
    const vaultText = `${vaultCount} file${vaultCount === 1 ? "" : "s"} · ${formatBytes(vaultBytes)}`;

    return [
      { label: "HEIC", value: heicText, tone: heicOk ? "ok" : "warn" },
      { label: "RAW", value: rawText, tone: rawOk ? "ok" : "warn" },
      { label: "Video", value: videoText, tone: videoOk ? "ok" : "warn" },
      { label: "Audio", value: audioText, tone: audioOk ? "ok" : "warn" },
      { label: "AI Runtime", value: aiRuntimeText, tone: isDirectMl ? "ok" : "accent" },
      { label: "Model", value: activeModelText, tone: "accent" },
      { label: "Cache", value: cacheText, tone: "" },
      { label: "Vault", value: vaultText, tone: "" },
    ];
  }

  function renderAboutDiagnostics(data) {
    const versionText = formatVersionBadge(data?.app_version || data?.version || el.appVersion?.textContent || "8.9.1");
    if (el.aboutVersionBadge) {
      el.aboutVersionBadge.textContent = versionText;
    }
    if (el.aboutMetaLine) {
      const parts = [resolveBuildMode(data)];
      const pyVer = data?.python_version || data?.python;
      if (pyVer) parts.push(`Python ${String(pyVer).replace(/^Python\s+/i, "")}`);
      const osInfo = data?.os || data?.platform || data?.os_info;
      if (osInfo) parts.push(String(osInfo));
      el.aboutMetaLine.textContent = parts.join(" · ");
    }
    renderAboutPills(extractAboutPills(data));
    renderAboutLicenses(data?.licenses);
  }

  async function openAboutModal() {
    if (!el.aboutModal) return;
    hideContextMenu();
    closeSettingsPopover();
    closeCommandPalette();
    closeShortcutsModal();

    const reqId = ++aboutRequestSeq;
    if (el.aboutVersionBadge) {
      el.aboutVersionBadge.textContent = formatVersionBadge(el.appVersion?.textContent || "8.9.1");
    }
    if (el.aboutMetaLine) {
      el.aboutMetaLine.textContent = "Loading runtime diagnostics…";
    }
    renderAboutPills(extractAboutPills(null));
    renderAboutLicenses(fallbackThirdPartyLicenses);
    el.aboutModal.classList.remove("hidden");
    el.btnAboutClose?.focus();

    try {
      const data = await apiFetch("/api/diagnostics");
      if (reqId !== aboutRequestSeq || el.aboutModal.classList.contains("hidden")) return;
      renderAboutDiagnostics(data);
    } catch (err) {
      if (reqId !== aboutRequestSeq || el.aboutModal.classList.contains("hidden")) return;
      if (el.aboutMetaLine) {
        el.aboutMetaLine.textContent = `Diagnostics unavailable (${err.message})`;
      }
    }
  }

  function closeAboutModal() {
    if (!el.aboutModal) return;
    el.aboutModal.classList.add("hidden");
  }

  const licenseDocCache = new Map();
  let activeLicenseDoc = "notices";

  async function loadLicenseDoc(docKey = "notices") {
    const key = String(docKey || "notices").trim().toLowerCase();
    activeLicenseDoc = key;
    if (el.licensesTabsBar) {
      el.licensesTabsBar.querySelectorAll("[data-license-doc]").forEach((btn) => {
        const isAct = btn.dataset.licenseDoc === key;
        btn.classList.toggle("is-active", isAct);
        btn.classList.toggle("btn-secondary", isAct);
        btn.classList.toggle("btn-ghost", !isAct);
        btn.setAttribute("aria-selected", isAct ? "true" : "false");
      });
    }
    if (licenseDocCache.has(key)) {
      const cached = licenseDocCache.get(key);
      if (el.licensesDocBadge) el.licensesDocBadge.textContent = cached.filename || key;
      if (el.licensesDocContent) {
        el.licensesDocContent.textContent = cached.content || "";
        el.licensesDocContent.scrollTop = 0;
      }
      return;
    }
    if (el.licensesDocContent) el.licensesDocContent.textContent = "Loading license text\u2026";
    try {
      const res = await apiFetch(`/api/about/license-text?doc=${encodeURIComponent(key)}`);
      if (activeLicenseDoc !== key) return;
      licenseDocCache.set(key, res);
      if (el.licensesDocBadge) el.licensesDocBadge.textContent = res?.filename || key;
      if (el.licensesDocContent) {
        el.licensesDocContent.textContent = res?.content || "";
        el.licensesDocContent.scrollTop = 0;
      }
    } catch (err) {
      if (activeLicenseDoc !== key) return;
      if (el.licensesDocContent) {
        el.licensesDocContent.textContent = `Could not load license document (${err?.message || "Unknown error"}).`;
      }
    }
  }

  function openLicensesModal(docKey = "notices") {
    if (!el.licensesModal) return;
    el.licensesModal.classList.remove("hidden");
    loadLicenseDoc(docKey);
    el.btnLicensesClose?.focus();
  }

  function closeLicensesModal() {
    if (!el.licensesModal) return;
    el.licensesModal.classList.add("hidden");
  }

  async function copyActiveLicenseText() {
    const text = el.licensesDocContent?.textContent || "";
    if (!text.trim()) return;
    await copyToClipboard(text);
    showToast("License text copied to clipboard.", "success");
  }

  async function openGitHubBugReport() {
    try {
      await apiFetch("/api/system/open-bug-report", { method: "POST" });
      showToast("Opened GitHub Bug Report form in your browser (tip: paste 'Copy Diagnostics' if helpful).", "info");
    } catch (err) {
      showToast(`Could not open GitHub Bug Report form: ${err?.message || "Unknown error"}`, "warning");
    }
  }

  function syncUpdateCheckUI({
    checking = false,
    tone = "",
    message = "",
    showReleaseBtn = false,
    releaseBtnStyle = "btn-primary",
    releaseLabel = "Download Update \u2197",
  } = {}) {
    for (const checkBtn of [el.btnSettingsCheckUpdates, el.btnAboutCheckUpdates]) {
      if (!checkBtn) continue;
      checkBtn.disabled = Boolean(checking);
      checkBtn.textContent = checking ? "Checking\u2026" : "Check for Updates";
    }

    for (const statusEl of [el.settingsUpdateStatus, el.aboutUpdateStatus]) {
      if (!statusEl) continue;
      statusEl.classList.remove("hidden", "is-up-to-date", "is-update-available", "is-error");
      if (tone === "up-to-date") statusEl.classList.add("is-up-to-date");
      else if (tone === "update-available") statusEl.classList.add("is-update-available");
      else if (tone === "error") statusEl.classList.add("is-error");
      statusEl.textContent = message;
    }

    el.aboutUpdateRow?.classList.remove("hidden");

    for (const relBtn of [el.btnSettingsOpenRelease, el.btnAboutOpenRelease]) {
      if (!relBtn) continue;
      if (showReleaseBtn) {
        relBtn.classList.remove("hidden", "btn-primary", "btn-secondary", "btn-ghost");
        relBtn.classList.add(releaseBtnStyle || "btn-primary");
        relBtn.textContent = releaseLabel;
      } else {
        relBtn.classList.add("hidden");
      }
    }
  }

  async function checkForAppUpdates() {
    if (state.updateCheckBusy) return;
    state.updateCheckBusy = true;
    syncUpdateCheckUI({
      checking: true,
      tone: "",
      message: "Checking GitHub Releases\u2026",
      showReleaseBtn: false,
    });

    try {
      const res = await apiFetch("/api/system/update-check");
      if (res?.release_url) {
        state.latestReleaseUrl = String(res.release_url).trim() || defaultGithubReleasesUrl;
      }
      if (res?.ok && res?.update_available) {
        const latestTag = formatVersionBadge(res.tag_name || res.latest_version || "");
        const currentVer = formatVersionBadge(res.current_version || el.appVersion?.textContent || "");
        syncUpdateCheckUI({
          checking: false,
          tone: "update-available",
          message: `Update available: ${latestTag} (installed: ${currentVer})`,
          showReleaseBtn: true,
          releaseBtnStyle: "btn-primary",
          releaseLabel: `Download ${latestTag} \u2197`,
        });
      } else if (res?.ok) {
        const currentClean = String(res.current_version || el.appVersion?.textContent || "")
          .trim()
          .replace(/^v+/i, "");
        syncUpdateCheckUI({
          checking: false,
          tone: "up-to-date",
          message: `You are up to date (v${currentClean}).`,
          showReleaseBtn: true,
          releaseBtnStyle: "btn-ghost",
          releaseLabel: "GitHub Releases \u2197",
        });
      } else {
        syncUpdateCheckUI({
          checking: false,
          tone: "error",
          message: String(res?.error || "Could not check GitHub Releases."),
          showReleaseBtn: Boolean(res?.release_url),
          releaseBtnStyle: "btn-ghost",
          releaseLabel: "GitHub Releases \u2197",
        });
      }
    } catch (err) {
      syncUpdateCheckUI({
        checking: false,
        tone: "error",
        message: String(err?.message || "Could not check GitHub Releases."),
        showReleaseBtn: false,
      });
    } finally {
      state.updateCheckBusy = false;
    }
  }

  async function openGitHubReleasePage(url = "") {
    const targetUrl = String(url || state.latestReleaseUrl || defaultGithubReleasesUrl).trim() || defaultGithubReleasesUrl;
    try {
      await apiFetch("/api/system/open-release-url", {
        method: "POST",
        body: { url: targetUrl },
      });
      showToast("Opened GitHub Releases in your browser.", "info");
    } catch (err) {
      showToast(`Could not open release page: ${err?.message || "Unknown error"}`, "warning");
    }
  }

  // -- Scan Profiles CRUD ---------------------------------------------------

  async function fetchProfiles() {
    try {
      const data = await apiFetch("/api/profiles");
      state.profiles = Array.isArray(data?.profiles) ? data.profiles : [];
      renderProfileSelect();
    } catch {
      state.profiles = [];
      renderProfileSelect();
    }
    updateEmptyStateActions();
  }

  function renderProfileSelect(selectedName = "") {
    const options = [`<option value="">Load profile...</option>`].concat(
      state.profiles.map(
        (p) => `<option value="${escapeHtml(p.name)}" ${p.name === selectedName ? "selected" : ""}>${escapeHtml(p.name)}</option>`
      )
    );
    el.selectProfile.innerHTML = options.join("");
    const hasSelection = Boolean(el.selectProfile.value);
    el.btnLoadProfile.disabled = !hasSelection;
    el.btnDeleteProfile.disabled = !hasSelection;
  }

  function loadProfileByName(name) {
    const profile = state.profiles.find((p) => p.name === name);
    el.btnLoadProfile.disabled = !profile;
    el.btnDeleteProfile.disabled = !profile;
    if (!profile) return;
    state.folders = Array.isArray(profile.folders) ? [...profile.folders] : [];
    state.protectedFolders = new Set(
      Array.isArray(profile.protected_folders)
        ? profile.protected_folders.filter((f) => state.folders.includes(f))
        : []
    );
    renderFolders();
    if (profile.mode) updateModeUI(profile.mode);
    if (profile.exact_algo) el.selectExactAlgo.value = profile.exact_algo;
    if (profile.similar_algo) el.selectSimilarAlgo.value = profile.similar_algo;
    updateAiModelInlineUI();
    if (typeof profile.threshold === "number") {
      el.inputThreshold.value = String(profile.threshold);
      el.thresholdValue.textContent = String(profile.threshold);
      el.inputVideoThreshold.value = String(profile.threshold);
      el.videoThresholdValue.textContent = String(profile.threshold);
      if (el.inputAudioThreshold && el.audioThresholdValue) {
        el.inputAudioThreshold.value = String(profile.threshold);
        el.audioThresholdValue.textContent = String(profile.threshold);
      }
    }
    if (Array.isArray(profile.exclude_patterns)) {
      el.inputExcludePatterns.value = profile.exclude_patterns.join(", ");
    } else if (typeof profile.exclude_patterns === "string") {
      el.inputExcludePatterns.value = profile.exclude_patterns;
    } else {
      el.inputExcludePatterns.value = "";
    }
    if (el.inputBurstMode) {
      el.inputBurstMode.checked = Boolean(profile.burst_mode);
    }
    el.inputProfileName.value = profile.name;
    showToast(`Loaded profile "${profile.name}".`, "success");
  }

  async function saveCurrentProfile() {
    const name = (el.inputProfileName.value || el.selectProfile.value || "").trim();
    if (!name) {
      el.inputProfileName.focus();
      showToast("Please enter a profile name before saving.", "warning");
      return;
    }
    try {
      await apiFetch("/api/profiles", {
        method: "POST",
        body: {
          name,
          folders: state.folders,
          protected_folders: [...state.protectedFolders],
          mode: state.mode,
          exact_algo: el.selectExactAlgo.value,
          similar_algo: el.selectSimilarAlgo.value,
          threshold:
            state.mode === "videos"
              ? Number(el.inputVideoThreshold.value)
              : state.mode === "audio"
                ? Number(el.inputAudioThreshold?.value ?? 8)
                : Number(el.inputThreshold.value),
          burst_mode: Boolean(el.inputBurstMode?.checked),
          exclude_patterns: el.inputExcludePatterns.value.trim(),
        },
      });
      await fetchProfiles();
      renderProfileSelect(name);
      showToast(`Profile "${name}" saved.`, "success");
    } catch (err) {
      showToast(`Failed to save profile: ${err.message}`, "error");
    }
  }

  async function deleteSelectedProfile() {
    const name = el.selectProfile.value;
    if (!name) return;
    const confirmed = await showConfirmModal("Delete Profile", `Delete saved scan profile "${name}"?`, "Delete");
    if (!confirmed) return;
    try {
      await apiFetch(`/api/profiles/${encodeURIComponent(name)}`, { method: "DELETE" });
      if (el.inputProfileName.value.trim() === name) {
        el.inputProfileName.value = "";
      }
      await fetchProfiles();
      showToast(`Profile "${name}" deleted.`, "info");
    } catch (err) {
      showToast(`Failed to delete profile: ${err.message}`, "error");
    }
  }

  return {
    resolveBuildMode,
    buildDiagnosticsFallbackText,
    copyDiagnostics,
    renderAboutLicenses,
    renderAboutPills,
    extractAboutPills,
    renderAboutDiagnostics,
    openAboutModal,
    closeAboutModal,
    openLicensesModal,
    closeLicensesModal,
    loadLicenseDoc,
    copyActiveLicenseText,
    openGitHubBugReport,
    syncUpdateCheckUI,
    checkForAppUpdates,
    openGitHubReleasePage,
    fetchProfiles,
    renderProfileSelect,
    loadProfileByName,
    saveCurrentProfile,
    deleteSelectedProfile,
  };
}
