/**
 * GlassBox Photo — Zero-Clutter Auto-Tagging Controller (Zero-Build ES Module)
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  extractXmpLeafTag as defaultExtractXmpLeafTag,
  getFileBasename as defaultGetFileBasename,
  showToast as defaultShowToast,
} from "./utils.js";

export const AUTO_TAG_MAX_BATCH = 100;

export function createAutoTagController({
  el,
  state,
  videoExts,
  isAudioMeta,
  findMetaAndSet,
  getVisibleSets,
  getBestMetaForSet,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  fetchResults,
  onTagsApplied = null,
  updateUndoRedoUI,
  setActionBusy,
  runHistory,
  closeOtherOverlays,
  escapeHtml = defaultEscapeHtml,
  extractXmpLeafTag = defaultExtractXmpLeafTag,
  getFileBasename = defaultGetFileBasename,
}) {
  const autoTagState = {
    open: false,
    loading: false,
    applying: false,
    clipReady: false,
    language: "en",
    items: [],
  };

  function applyXmpSidecarNaming(val) {
    const norm = String(val || "").trim().toLowerCase() === "stem" ? "stem" : "filename";
    state.xmpSidecarNaming = norm;
    if (el.selectXmpNaming) el.selectXmpNaming.value = norm;
  }

  function applyAutoTagLanguage(val) {
    const norm = String(val || "").trim().toLowerCase() === "de" ? "de" : "en";
    state.autoTagLanguage = norm;
    if (el.selectAutotagLang) el.selectAutotagLang.value = norm;
  }

  function applyAutoTagIncludeSeason(val) {
    const enabled = Boolean(val);
    state.autoTagIncludeSeason = enabled;
    if (el.chkAutotagSeason) el.chkAutotagSeason.checked = enabled;
  }

  function applyAutoTagIncludeLocation(val) {
    const enabled = val !== false;
    state.autoTagIncludeLocation = enabled;
    if (el.chkAutotagLocation) el.chkAutotagLocation.checked = enabled;
  }

  function applyAutoTagMaxPerPhoto(val) {
    const parsed = Math.round(Number(val));
    const clamped = Number.isFinite(parsed) ? Math.max(1, Math.min(15, parsed)) : 5;
    state.autoTagMaxPerPhoto = clamped;
    if (el.inputAutotagMax) el.inputAutotagMax.value = String(clamped);
  }

  function isEligibleAutoTagMeta(meta) {
    if (!meta || !meta.path) return false;
    if (meta.is_protected) return false;
    const ext = (String(meta.name || meta.path).split(".").pop() || "").toUpperCase();
    if (state.mode === "audio" || isAudioMeta(meta)) return false;
    if (typeof meta.duration === "number" || videoExts.has(ext)) return false;
    return true;
  }

  function collectAutoTagTargetPaths() {
    const collected = [];
    const seen = new Set();
    const pushPath = (p) => {
      if (!p || seen.has(p)) return;
      seen.add(p);
      collected.push(p);
    };

    if (state.selectedPaths.size > 0) {
      for (const path of state.selectedPaths) {
        const found = findMetaAndSet(path);
        if (found?.meta) {
          if (isEligibleAutoTagMeta(found.meta)) pushPath(path);
        } else {
          const ext = (String(path).split(".").pop() || "").toUpperCase();
          if (!videoExts.has(ext)) pushPath(path);
        }
      }
      const totalFound = collected.length;
      return {
        paths: collected.slice(0, AUTO_TAG_MAX_BATCH),
        totalFound,
        truncated: totalFound > AUTO_TAG_MAX_BATCH,
        source: "selected",
      };
    }

    const visibleSets = getVisibleSets();
    if (state.mode === "keywords" || state.mode === "highlights" || state.mode === "all_photos") {
      for (const dupSet of visibleSets) {
        for (const meta of dupSet?.metas || []) {
          if (isEligibleAutoTagMeta(meta)) pushPath(meta.path);
        }
      }
    } else if (state.mode === "reverse") {
      for (const dupSet of visibleSets) {
        for (const meta of dupSet?.metas || []) {
          if (!meta?.is_query && isEligibleAutoTagMeta(meta)) pushPath(meta.path);
        }
      }
    } else {
      for (const dupSet of visibleSets) {
        const best = getBestMetaForSet(dupSet);
        if (isEligibleAutoTagMeta(best)) pushPath(best.path);
      }
    }

    const totalFound = collected.length;
    return {
      paths: collected.slice(0, AUTO_TAG_MAX_BATCH),
      totalFound,
      truncated: totalFound > AUTO_TAG_MAX_BATCH,
      source: "best",
    };
  }

  function formatAutoTagTargetBadgeHtml(writeTarget) {
    if (writeTarget === "darktable_bridge") {
      return `<span class="autotag-target-badge is-dt" title="Queued for darktable Lua Bridge">DT Bridge</span>`;
    }
    if (writeTarget === "lightroom_bridge") {
      return `<span class="autotag-target-badge is-lr" title="Queued for Lightroom Classic Bridge">LR Bridge</span>`;
    }
    return `<span class="autotag-target-badge is-xmp" title="Writes sidecar .xmp only — original photo file untouched">XMP Sidecar &middot; Original Untouched</span>`;
  }

  function renderAutoTagChipHtml(itemIdx, tagObj, tierClass, isSelected) {
    const tagVal = String(tagObj?.tag || "").trim();
    const label = String(tagObj?.label || extractXmpLeafTag(tagVal) || tagVal).trim();
    const category = String(tagObj?.category || "").trim().toLowerCase();
    const isPlace = category === "place";
    const score = typeof tagObj?.score === "number" && Number.isFinite(tagObj.score) ? tagObj.score : null;
    const scorePct = score !== null && score > 0 && score <= 1 ? `${Math.round(score * 100)}%` : "";
    const existingNote = tagObj?.existing ? " · Already saved in XMP" : "";
    const titleText = `${tagVal}${scorePct ? ` (${scorePct})` : ""}${existingNote}`;

    return `
      <button type="button"
              class="autotag-chip ${tierClass} ${isPlace ? "is-place place" : ""} ${isSelected ? "is-selected" : ""} ${tagObj?.existing ? "is-existing" : ""}"
              data-autotag-toggle="1"
              data-item-idx="${itemIdx}"
              data-tag="${escapeHtml(tagVal)}"
              aria-pressed="${isSelected ? "true" : "false"}"
              title="${escapeHtml(titleText)}">
        ${isPlace ? `<span class="autotag-chip-pin" aria-hidden="true">&#128205;</span>` : ""}
        <span class="autotag-chip-label">${escapeHtml(label)}</span>
        ${scorePct ? `<span class="autotag-chip-score">${scorePct}</span>` : ""}
        ${tagObj?.existing ? `<span class="autotag-chip-saved">Saved</span>` : ""}
      </button>
    `;
  }

  function renderAutoTagCardHtml(item, idx) {
    const thumbUrl = `/api/thumbnail?path=${encodeURIComponent(item.path)}&size=96`;
    const targetBadge = formatAutoTagTargetBadgeHtml(item.write_target);
    const autoChips = (item.auto_tags || [])
      .map((t) => renderAutoTagChipHtml(idx, t, "is-tier1", item.selected.has(t.tag)))
      .join("");
    const suggestedChips = (item.suggested_tags || [])
      .map((t) => renderAutoTagChipHtml(idx, t, "is-tier2", item.selected.has(t.tag)))
      .join("");
    const customChips = (item.customTags || [])
      .map((ct) =>
        renderAutoTagChipHtml(
          idx,
          { tag: ct, label: extractXmpLeafTag(ct), score: null, existing: false },
          "is-custom",
          item.selected.has(ct)
        )
      )
      .join("");

    const existingTags = Array.isArray(item.existing_tags) ? item.existing_tags : [];
    const existingHtml = existingTags.length
      ? `
        <div class="autotag-existing-row">
          <span class="autotag-existing-label">Saved:</span>
          ${existingTags
            .map(
              (t) =>
                `<span class="autotag-saved-pill" title="${escapeHtml(t)}">#${escapeHtml(extractXmpLeafTag(t))}</span>`
            )
            .join("")}
        </div>
      `
      : "";

    const hasAuto = (item.auto_tags || []).length > 0;
    const hasSuggested = (item.suggested_tags || []).length > 0;
    const hasCustom = (item.customTags || []).length > 0;
    const emptyNotice =
      !hasAuto && !hasSuggested && !hasCustom
        ? `<span class="autotag-no-suggestions">No automatic suggestions — add a custom tag below.</span>`
        : "";

    return `
      <article class="autotag-card" data-autotag-card="${idx}" role="listitem">
        <div class="autotag-card-thumb-wrap">
          <img class="autotag-card-thumb" src="${thumbUrl}" loading="lazy" alt="${escapeHtml(item.name)}"
               data-img-fallback="hide" />
        </div>
        <div class="autotag-card-body">
          <div class="autotag-card-header">
            <div class="autotag-card-title-row">
              <span class="autotag-card-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
              ${targetBadge}
            </div>
            <div class="autotag-card-mini-actions">
              <button type="button" class="btn btn-ghost btn-xs autotag-mini-btn" data-autotag-item-all="${idx}" title="Select all tags for this photo">All</button>
              <button type="button" class="btn btn-ghost btn-xs autotag-mini-btn" data-autotag-item-none="${idx}" title="Clear all tags for this photo">None</button>
            </div>
          </div>

          <div class="autotag-chips-section">
            ${autoChips}
            ${customChips}
            ${suggestedChips}
            ${emptyNotice}
          </div>

          ${existingHtml}

          <div class="autotag-custom-row">
            <input type="text"
                   class="input-text input-compact autotag-custom-input"
                   data-autotag-custom-input="${idx}"
                   placeholder="+ Custom tag… (Enter or comma)"
                   aria-label="Add custom tag for ${escapeHtml(item.name)}"
                   autocomplete="off"
                   spellcheck="false" />
            <button type="button" class="btn btn-secondary btn-xs" data-autotag-custom-add="${idx}">+ Add</button>
          </div>
        </div>
      </article>
    `;
  }

  function renderAutoTagList() {
    if (!el.autotagList) return;
    if (!autoTagState.items.length) {
      el.autotagList.innerHTML = `<div class="autotag-empty">No photos available for auto-tagging.</div>`;
      return;
    }
    el.autotagList.innerHTML = autoTagState.items.map((item, idx) => renderAutoTagCardHtml(item, idx)).join("");
  }

  function parseCustomTagInput(rawValue) {
    const raw = String(rawValue || "");
    if (!raw.trim()) return [];
    const out = [];
    const seen = new Set();
    for (const part of raw.split(/[,;\n]+/)) {
      const cleaned = part.trim().replace(/^#+/, "").trim();
      if (!cleaned) continue;
      const key = cleaned.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push(cleaned);
    }
    return out;
  }

  function getPendingCustomTagsForIdx(idx) {
    const input = el.autotagList?.querySelector(`[data-autotag-custom-input="${idx}"]`);
    if (!input) return [];
    return parseCustomTagInput(input.value);
  }

  function updateAutoTagSummary() {
    let dtCount = 0;
    let lrCount = 0;
    let xmpCount = 0;
    let totalTags = 0;

    autoTagState.items.forEach((item, idx) => {
      const effective = new Set(item.selected);
      for (const pending of getPendingCustomTagsForIdx(idx)) {
        effective.add(pending);
      }
      const n = effective.size;
      if (n > 0) {
        totalTags += n;
        if (item.write_target === "darktable_bridge") dtCount++;
        else if (item.write_target === "lightroom_bridge") lrCount++;
        else xmpCount++;
      }
    });

    const parts = [];
    if (dtCount > 0) {
      parts.push(`${dtCount} ${dtCount === 1 ? "photo" : "photos"} \u2192 darktable Bridge`);
    }
    if (lrCount > 0) {
      parts.push(`${lrCount} ${lrCount === 1 ? "photo" : "photos"} \u2192 Lightroom Bridge`);
    }
    if (xmpCount > 0) {
      parts.push(`${xmpCount} ${xmpCount === 1 ? "photo" : "photos"} \u2192 .xmp sidecars`);
    }
    parts.push(`${totalTags} ${totalTags === 1 ? "tag" : "tags"} selected`);

    if (el.autotagSummary) {
      el.autotagSummary.textContent = parts.join(" \u00b7 ");
    }
    if (el.btnAutotagApply) {
      el.btnAutotagApply.disabled = autoTagState.loading || autoTagState.applying || totalTags === 0;
    }
  }

  function syncAutoTagCardChipsDom(idx) {
    const item = autoTagState.items[idx];
    const card = el.autotagList?.querySelector(`[data-autotag-card="${idx}"]`);
    if (!item || !card) return;
    card.querySelectorAll("[data-autotag-toggle]").forEach((btn) => {
      const tag = btn.dataset.tag || "";
      const active = item.selected.has(tag);
      btn.classList.toggle("is-selected", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
  }

  function commitCustomTagsIntoItem(item, tags) {
    let addedAny = false;
    for (const cleaned of tags) {
      const lower = cleaned.toLowerCase();
      const matchingAuto = (item.auto_tags || []).find(
        (t) => String(t?.tag || "").toLowerCase() === lower
      );
      const matchingSuggested = (item.suggested_tags || []).find(
        (t) => String(t?.tag || "").toLowerCase() === lower
      );
      const matchingCustom = (item.customTags || []).find((ct) => ct.toLowerCase() === lower);

      if (matchingAuto) {
        item.selected.add(matchingAuto.tag);
      } else if (matchingSuggested) {
        item.selected.add(matchingSuggested.tag);
      } else if (matchingCustom) {
        item.selected.add(matchingCustom);
      } else {
        item.customTags.push(cleaned);
        item.selected.add(cleaned);
      }
      addedAny = true;
    }
    return addedAny;
  }

  function addCustomTagToAutoTagItem(idx, rawValue, { rerender = true, refocus = true } = {}) {
    const item = autoTagState.items[idx];
    if (!item) return false;
    const parsedTags = parseCustomTagInput(rawValue);
    if (!parsedTags.length) return false;
    const changed = commitCustomTagsIntoItem(item, parsedTags);

    if (rerender) {
      const card = el.autotagList?.querySelector(`[data-autotag-card="${idx}"]`);
      if (card) {
        const wrapper = document.createElement("div");
        wrapper.innerHTML = renderAutoTagCardHtml(item, idx).trim();
        const freshCard = wrapper.firstElementChild;
        if (freshCard) {
          card.replaceWith(freshCard);
          if (refocus) {
            const input = freshCard.querySelector(`[data-autotag-custom-input="${idx}"]`);
            if (input) input.focus();
          }
        }
      }
    }
    updateAutoTagSummary();
    return changed;
  }

  function flushPendingCustomTagInputs() {
    if (!el.autotagList) return;
    let committedAny = false;
    el.autotagList.querySelectorAll("[data-autotag-custom-input]").forEach((input) => {
      const idx = Number(input.dataset.autotagCustomInput);
      const val = String(input.value || "").trim();
      if (!val) return;
      const item = autoTagState.items[idx];
      if (!item) return;
      const parsedTags = parseCustomTagInput(val);
      if (parsedTags.length) {
        commitCustomTagsIntoItem(item, parsedTags);
        input.value = "";
        committedAny = true;
      }
    });
    if (committedAny) {
      renderAutoTagList();
      updateAutoTagSummary();
    }
  }

  function closeAutoTagModal() {
    autoTagState.open = false;
    autoTagState.loading = false;
    autoTagState.applying = false;
    el.autotagModal?.classList.add("hidden");
  }

  async function openAutoTagModal(overridePaths = null) {
    if (!el.autotagModal || state.actionInProgress) return;
    let paths = [];
    let totalFound = 0;
    let truncated = false;
    if (Array.isArray(overridePaths) && overridePaths.length > 0) {
      const seen = new Set();
      for (const raw of overridePaths) {
        const p = String(raw || "").trim();
        if (!p || seen.has(p)) continue;
        const found = findMetaAndSet(p);
        if (found?.meta && !isEligibleAutoTagMeta(found.meta)) continue;
        seen.add(p);
        paths.push(p);
      }
      totalFound = paths.length;
      if (paths.length > AUTO_TAG_MAX_BATCH) {
        paths = paths.slice(0, AUTO_TAG_MAX_BATCH);
        truncated = true;
      }
    } else {
      const collected = collectAutoTagTargetPaths();
      paths = collected.paths;
      totalFound = collected.totalFound;
      truncated = collected.truncated;
    }
    if (!paths.length) {
      showToast("No eligible photos found to auto-tag.", "warning");
      return;
    }
    if (truncated) {
      showToast(
        `Auto-Tag batch limited to first ${AUTO_TAG_MAX_BATCH} of ${totalFound.toLocaleString()} photos.`,
        "info"
      );
    }

    if (typeof closeOtherOverlays === "function") {
      closeOtherOverlays();
    }

    autoTagState.open = true;
    autoTagState.loading = true;
    autoTagState.applying = false;
    autoTagState.items = [];

    el.autotagModal.classList.remove("hidden");
    el.autotagLoading?.classList.remove("hidden");
    el.autotagEnginePill?.classList.add("hidden");
    if (el.autotagList) el.autotagList.innerHTML = "";
    if (el.autotagSummary) el.autotagSummary.textContent = `Analyzing ${paths.length} ${paths.length === 1 ? "photo" : "photos"}…`;
    if (el.btnAutotagApply) el.btnAutotagApply.disabled = true;
    if (el.btnAutotagSelectAll) el.btnAutotagSelectAll.disabled = true;
    if (el.btnAutotagClearAll) el.btnAutotagClearAll.disabled = true;

    try {
      const res = await apiFetch("/api/autotag/suggest", {
        method: "POST",
        body: { paths },
      });
      if (!autoTagState.open) return;

      autoTagState.clipReady = Boolean(res?.clip_ready);
      autoTagState.language = res?.language === "de" ? "de" : "en";
      const rawItems = Array.isArray(res?.items) ? res.items : [];
      autoTagState.items = rawItems.map((it) => {
        const autoTags = Array.isArray(it.auto_tags) ? it.auto_tags : [];
        const suggestedTags = Array.isArray(it.suggested_tags) ? it.suggested_tags : [];
        const existingTags = Array.isArray(it.existing_tags) ? it.existing_tags : [];
        const selected = new Set(autoTags.map((t) => String(t?.tag || "").trim()).filter(Boolean));
        return {
          path: String(it.path || ""),
          name: String(it.name || getFileBasename(it.path || "")),
          write_target: String(it.write_target || "xmp_sidecar"),
          auto_tags: autoTags,
          suggested_tags: suggestedTags,
          existing_tags: existingTags,
          selected,
          customTags: [],
        };
      });

      autoTagState.loading = false;
      el.autotagLoading?.classList.add("hidden");
      if (el.autotagEnginePill) {
        el.autotagEnginePill.textContent = autoTagState.clipReady
          ? `CLIP + EXIF (${autoTagState.language.toUpperCase()})`
          : `EXIF Only (${autoTagState.language.toUpperCase()})`;
        el.autotagEnginePill.classList.remove("hidden");
      }
      if (el.btnAutotagSelectAll) el.btnAutotagSelectAll.disabled = autoTagState.items.length === 0;
      if (el.btnAutotagClearAll) el.btnAutotagClearAll.disabled = autoTagState.items.length === 0;

      renderAutoTagList();
      updateAutoTagSummary();
    } catch (err) {
      if (!autoTagState.open) return;
      autoTagState.loading = false;
      el.autotagLoading?.classList.add("hidden");
      if (el.autotagList) {
        el.autotagList.innerHTML = `<div class="autotag-empty autotag-error">Failed to analyze photos: ${escapeHtml(err.message)}</div>`;
      }
      if (el.autotagSummary) el.autotagSummary.textContent = "Analysis failed";
      showToast(`Auto-Tag analysis failed: ${err.message}`, "error");
    }
  }

  async function applyAutoTagSelection() {
    if (autoTagState.loading || autoTagState.applying || state.actionInProgress) return;
    // Commit any custom tag text still typed into "+ Custom tag..." inputs before applying
    flushPendingCustomTagInputs();
    const itemsPayload = {};
    let totalSelected = 0;
    for (const item of autoTagState.items) {
      if (item.path && item.selected.size > 0) {
        const tags = [...item.selected].map((t) => String(t).trim()).filter(Boolean);
        if (tags.length > 0) {
          itemsPayload[item.path] = tags;
          totalSelected += tags.length;
        }
      }
    }
    if (totalSelected === 0) return;

    try {
      autoTagState.applying = true;
      setActionBusy(true);
      if (el.btnAutotagApply) {
        el.btnAutotagApply.disabled = true;
        el.btnAutotagApply.textContent = "Applying…";
      }

      const res = await apiFetch("/api/autotag/apply", {
        method: "POST",
        body: {
          items: itemsPayload,
          xmp_sidecar_naming: state.xmpSidecarNaming,
        },
      });

      if (typeof res?.can_undo === "boolean") state.canUndo = res.can_undo;
      if (typeof res?.undo_label === "string") state.undoLabel = res.undo_label;
      if (typeof res?.redo_label === "string") state.redoLabel = res.redo_label;
      updateUndoRedoUI(res);

      closeAutoTagModal();
      const appliedPaths = Object.keys(itemsPayload).filter(Boolean);
      await fetchResults(false);
      if (typeof onTagsApplied === "function") {
        await onTagsApplied(appliedPaths);
      }

      const bridgeFiles = Number(res?.bridge_files || 0);
      const bridgeTags = Number(res?.bridge_tags || 0);
      const xmpFiles = Number(res?.xmp_files || 0);
      const xmpTags = Number(res?.xmp_tags || 0);
      const providerRaw = String(res?.bridge_provider || state.catalogProvider || "").toLowerCase();
      const bridgeApp = providerRaw === "darktable" ? "darktable" : "Lightroom";

      const msgParts = [];
      if (xmpFiles > 0) {
        msgParts.push(`Wrote ${xmpTags} tags to ${xmpFiles} .xmp sidecar${xmpFiles === 1 ? "" : "s"}`);
      }
      if (bridgeFiles > 0) {
        msgParts.push(
          `Queued ${bridgeTags} tags for ${bridgeFiles} photo${bridgeFiles === 1 ? "" : "s"} — Click "Import Actions from GlassBox Photo" in ${bridgeApp}`
        );
      }
      const toastMsg = msgParts.length
        ? `${msgParts.join(". ")}.`
        : `Applied ${totalSelected} tags successfully.`;

      const toastOpts = { durationMs: 6500 };
      if (xmpFiles > 0 && res?.can_undo !== false) {
        toastOpts.actionLabel = "Undo";
        toastOpts.onAction = () => runHistory("undo");
      }
      showToast(toastMsg, "success", toastOpts);
    } catch (err) {
      showToast(`Auto-Tag apply failed: ${err.message}`, "error");
    } finally {
      autoTagState.applying = false;
      setActionBusy(false);
      if (el.btnAutotagApply) {
        el.btnAutotagApply.textContent = "Apply Selected Tags";
      }
      updateAutoTagSummary();
    }
  }

  function bindEvents() {
    el.btnAutoTag?.addEventListener("click", openAutoTagModal);
    el.btnAutotagClose?.addEventListener("click", closeAutoTagModal);
    el.btnAutotagCancel?.addEventListener("click", closeAutoTagModal);
    el.btnAutotagApply?.addEventListener("click", applyAutoTagSelection);
    el.autotagModal?.addEventListener("click", (e) => {
      if (e.target === el.autotagModal) closeAutoTagModal();
    });
    el.btnAutotagSelectAll?.addEventListener("click", () => {
      autoTagState.items.forEach((item, idx) => {
        const next = new Set(
          (item.auto_tags || []).map((t) => String(t?.tag || "").trim()).filter(Boolean)
        );
        for (const ct of item.customTags || []) {
          if (ct) next.add(ct);
        }
        item.selected = next;
        syncAutoTagCardChipsDom(idx);
      });
      updateAutoTagSummary();
    });
    el.btnAutotagClearAll?.addEventListener("click", () => {
      autoTagState.items.forEach((item, idx) => {
        item.selected.clear();
        syncAutoTagCardChipsDom(idx);
      });
      updateAutoTagSummary();
    });
    el.autotagList?.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-autotag-toggle]");
      if (chip) {
        const idx = Number(chip.dataset.itemIdx);
        const tag = chip.dataset.tag || "";
        const item = autoTagState.items[idx];
        if (!item || !tag) return;
        if (item.selected.has(tag)) item.selected.delete(tag);
        else item.selected.add(tag);
        const active = item.selected.has(tag);
        chip.classList.toggle("is-selected", active);
        chip.setAttribute("aria-pressed", active ? "true" : "false");
        updateAutoTagSummary();
        return;
      }
      const allBtn = e.target.closest("[data-autotag-item-all]");
      if (allBtn) {
        const idx = Number(allBtn.dataset.autotagItemAll);
        const item = autoTagState.items[idx];
        if (!item) return;
        for (const t of item.auto_tags || []) if (t?.tag) item.selected.add(t.tag);
        for (const t of item.suggested_tags || []) if (t?.tag) item.selected.add(t.tag);
        for (const ct of item.customTags || []) if (ct) item.selected.add(ct);
        syncAutoTagCardChipsDom(idx);
        updateAutoTagSummary();
        return;
      }
      const noneBtn = e.target.closest("[data-autotag-item-none]");
      if (noneBtn) {
        const idx = Number(noneBtn.dataset.autotagItemNone);
        const item = autoTagState.items[idx];
        if (!item) return;
        item.selected.clear();
        syncAutoTagCardChipsDom(idx);
        updateAutoTagSummary();
        return;
      }
      const addBtn = e.target.closest("[data-autotag-custom-add]");
      if (addBtn) {
        const idx = Number(addBtn.dataset.autotagCustomAdd);
        const input = el.autotagList.querySelector(`[data-autotag-custom-input="${idx}"]`);
        if (input) {
          addCustomTagToAutoTagItem(idx, input.value);
        }
      }
    });
    el.autotagList?.addEventListener("input", (e) => {
      const input = e.target.closest("[data-autotag-custom-input]");
      if (!input) return;
      updateAutoTagSummary();
    });
    el.autotagList?.addEventListener("keydown", (e) => {
      const input = e.target.closest("[data-autotag-custom-input]");
      if (!input) return;
      if (e.key === "Enter") {
        e.preventDefault();
        const idx = Number(input.dataset.autotagCustomInput);
        addCustomTagToAutoTagItem(idx, input.value);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeAutoTagModal();
      }
    });
  }

  return {
    applyXmpSidecarNaming,
    applyAutoTagLanguage,
    applyAutoTagIncludeSeason,
    applyAutoTagIncludeLocation,
    applyAutoTagMaxPerPhoto,
    openAutoTagModal,
    closeAutoTagModal,
    applyAutoTagSelection,
    bindEvents,
  };
}
