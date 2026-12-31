/**
 * DupFinder Pro — Non-Destructive XMP Metadata Editor Controller (Zero-Build ES Module)
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  getFileBasename as defaultGetFileBasename,
  showToast as defaultShowToast,
} from "./utils.js";

function _leafTag(raw) {
  const s = String(raw || "").trim();
  if (!s) return "";
  const idx = s.lastIndexOf("|");
  return (idx >= 0 ? s.slice(idx + 1) : s).trim();
}

function _isAiTag(raw) {
  return String(raw || "").trim().toLowerCase().startsWith("dupfinder|");
}

export function createXmpEditorController({
  el,
  state,
  apiFetch = defaultApiFetch,
  escapeHtml = defaultEscapeHtml,
  showToast = defaultShowToast,
  getFileBasename = defaultGetFileBasename,
  updateUndoRedoUI = null,
  runHistory = null,
  onRefreshAfterSave = null,
  onOpenAutoTag = null,
}) {
  const _xmpState = {
    paths: [],
    rating: null,
    label: "",
    tags: [],
    tagsDirty: false,
    addedTags: new Set(),
    removedTags: new Set(),
    touched: {
      rating: false,
      label: false,
      title: false,
      location: false,
      description: false,
    },
    saving: false,
    previousFocus: null,
  };

  function closeXmpEditorModal() {
    const prev = _xmpState.previousFocus;
    _xmpState.previousFocus = null;
    el.xmpEditorModal?.classList.add("hidden");
    if (prev && typeof prev.focus === "function" && document.contains(prev)) {
      try {
        prev.focus({ preventScroll: true });
      } catch {
        prev.focus();
      }
    }
  }

  function _syncXmpEditorControlsDom() {
    el.xmpRatingStars?.querySelectorAll("[data-xmp-rating]").forEach((btn) => {
      const val = Number(btn.dataset.xmpRating);
      const active = _xmpState.rating !== null && Number(_xmpState.rating) === val;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    el.xmpLabelPicker?.querySelectorAll("[data-xmp-label]").forEach((btn) => {
      const val = btn.dataset.xmpLabel || "";
      const active = String(_xmpState.label || "").toLowerCase() === val.toLowerCase();
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
  }

  function _renderTagsChips() {
    if (!el.xmpTagsChips) return;
    const isMulti = _xmpState.paths.length > 1;
    if (el.xmpTagsHint) {
      if (isMulti) {
        el.xmpTagsHint.textContent = _xmpState.tags.length
          ? `${_xmpState.tags.length} tag(s) across selection · click to edit, × to remove from all`
          : "Add tags to apply to all selected photos";
      } else {
        el.xmpTagsHint.textContent = _xmpState.tags.length
          ? `${_xmpState.tags.length} tag(s) · click text to rename, × to remove`
          : "No tags yet";
      }
    }
    if (!_xmpState.tags.length) {
      el.xmpTagsChips.innerHTML = `<span class="xmp-tags-empty">No XMP tags — add below or click Auto-Tag…</span>`;
      return;
    }
    el.xmpTagsChips.innerHTML = _xmpState.tags
      .map((rawTag, idx) => {
        const leaf = _leafTag(rawTag) || rawTag;
        const aiCls = _isAiTag(rawTag) ? " is-ai" : "";
        const tip = _isAiTag(rawTag)
          ? `AI tag (${rawTag}) — click to edit or × to remove`
          : `${rawTag} — click to edit or × to remove`;
        return `
          <span class="xmp-tag-chip${aiCls}" title="${escapeHtml(tip)}">
            <button type="button" class="xmp-tag-chip-text" data-xmp-edit-idx="${idx}">#${escapeHtml(leaf)}</button>
            <button type="button" class="xmp-tag-chip-remove" data-xmp-remove-idx="${idx}" aria-label="Remove ${escapeHtml(leaf)}">&times;</button>
          </span>
        `;
      })
      .join("");
  }

  function _addTagsFromRawInput(rawText) {
    const parts = String(rawText || "")
      .split(",")
      .map((p) => p.trim().replace(/^#+/, "").trim())
      .filter(Boolean);
    if (!parts.length) return false;
    let changed = false;
    const existingKeys = new Set(
      _xmpState.tags.flatMap((t) => [t.toLowerCase(), _leafTag(t).toLowerCase()])
    );
    for (const tag of parts) {
      const low = tag.toLowerCase();
      const leafLow = _leafTag(tag).toLowerCase();
      if (!low || existingKeys.has(low) || existingKeys.has(leafLow)) {
        continue;
      }
      _xmpState.tags.push(tag);
      existingKeys.add(low);
      existingKeys.add(leafLow);
      _xmpState.addedTags.add(tag);
      for (const prevRem of [..._xmpState.removedTags]) {
        if (prevRem.toLowerCase() === low || _leafTag(prevRem).toLowerCase() === leafLow) {
          _xmpState.removedTags.delete(prevRem);
        }
      }
      _xmpState.tagsDirty = true;
      changed = true;
    }
    if (changed) {
      _renderTagsChips();
    }
    return changed;
  }

  function _removeTagAtIndex(idx) {
    if (idx < 0 || idx >= _xmpState.tags.length) return null;
    const [removed] = _xmpState.tags.splice(idx, 1);
    if (removed) {
      _xmpState.tagsDirty = true;
      const remLow = removed.toLowerCase();
      let wasNewlyAdded = false;
      for (const a of [..._xmpState.addedTags]) {
        if (a.toLowerCase() === remLow) {
          _xmpState.addedTags.delete(a);
          wasNewlyAdded = true;
        }
      }
      if (!wasNewlyAdded) {
        _xmpState.removedTags.add(removed);
      }
      _renderTagsChips();
    }
    return removed || null;
  }

  async function openXmpEditorModal(paths) {
    const cleanPaths = (Array.isArray(paths) ? paths : [paths])
      .map((p) => String(p || "").trim())
      .filter(Boolean);
    if (!cleanPaths.length || !el.xmpEditorModal) {
      showToast("Select a photo first to edit XMP metadata.", "info");
      return;
    }
    _xmpState.paths = cleanPaths;
    _xmpState.rating = null;
    _xmpState.label = "";
    _xmpState.tags = [];
    _xmpState.tagsDirty = false;
    _xmpState.addedTags.clear();
    _xmpState.removedTags.clear();
    _xmpState.touched = {
      rating: false,
      label: false,
      title: false,
      location: false,
      description: false,
    };

    if (el.xmpEditorFilename) {
      el.xmpEditorFilename.textContent =
        cleanPaths.length === 1 ? getFileBasename(cleanPaths[0]) : `${cleanPaths.length} photos`;
    }
    if (el.xmpTitleInput) el.xmpTitleInput.value = "";
    if (el.xmpLocationInput) el.xmpLocationInput.value = "";
    if (el.xmpDescInput) el.xmpDescInput.value = "";
    if (el.xmpTagAddInput) el.xmpTagAddInput.value = "";
    el.xmpEditorCatalogHint?.classList.add("hidden");
    _syncXmpEditorControlsDom();
    _renderTagsChips();
    _xmpState.previousFocus =
      document.activeElement && document.activeElement !== document.body
        ? document.activeElement
        : null;
    el.xmpEditorModal.classList.remove("hidden");
    el.xmpTitleInput?.focus?.();

    if (cleanPaths.length === 1) {
      try {
        const data = await apiFetch(`/api/xmp/metadata?path=${encodeURIComponent(cleanPaths[0])}`);
        _xmpState.rating = typeof data?.rating === "number" ? data.rating : null;
        _xmpState.label = String(data?.label || "");
        _xmpState.tags = Array.isArray(data?.tags)
          ? data.tags.map((t) => String(t || "").trim()).filter(Boolean)
          : [];
        if (el.xmpTitleInput) el.xmpTitleInput.value = String(data?.title || "");
        if (el.xmpLocationInput) el.xmpLocationInput.value = String(data?.location || "");
        if (el.xmpDescInput) el.xmpDescInput.value = String(data?.description || "");
        el.xmpEditorCatalogHint?.classList.toggle("hidden", !data?.in_catalog);
        _syncXmpEditorControlsDom();
        _renderTagsChips();
      } catch (err) {
        showToast(`Could not load XMP metadata: ${err.message}`, "warning");
      }
    } else {
      // Load existing tags across up to 12 selected photos so AI/manual tags can be inspected & removed in batch
      const samplePaths = cleanPaths.slice(0, 12);
      try {
        const settled = await Promise.allSettled(
          samplePaths.map((p) => apiFetch(`/api/xmp/metadata?path=${encodeURIComponent(p)}`))
        );
        const merged = [];
        const seen = new Set();
        let anyInCatalog = false;
        for (const r of settled) {
          if (r.status !== "fulfilled" || !r.value) continue;
          if (r.value.in_catalog) anyInCatalog = true;
          const tlist = Array.isArray(r.value.tags) ? r.value.tags : [];
          for (const t of tlist) {
            const clean = String(t || "").trim();
            const key = _leafTag(clean).toLowerCase() || clean.toLowerCase();
            if (clean && !seen.has(key)) {
              seen.add(key);
              merged.push(clean);
            }
          }
        }
        _xmpState.tags = merged;
        el.xmpEditorCatalogHint?.classList.toggle("hidden", !anyInCatalog);
        _renderTagsChips();
      } catch {
        // Non-fatal: user can still add tags in batch
      }
    }
  }

  async function saveXmpEditorModal() {
    if (_xmpState.saving || !_xmpState.paths.length) return;
    if (el.xmpTagAddInput && el.xmpTagAddInput.value.trim()) {
      _addTagsFromRawInput(el.xmpTagAddInput.value);
      el.xmpTagAddInput.value = "";
    }

    const isMulti = _xmpState.paths.length > 1;
    const body = { paths: _xmpState.paths };
    if (!isMulti) {
      body.rating = _xmpState.rating;
      body.label = _xmpState.label;
      body.title = el.xmpTitleInput ? el.xmpTitleInput.value : null;
      body.location = el.xmpLocationInput ? el.xmpLocationInput.value : null;
      body.description = el.xmpDescInput ? el.xmpDescInput.value : null;
      if (_xmpState.tagsDirty) {
        body.tags = [..._xmpState.tags];
      }
    } else {
      if (_xmpState.touched.rating) body.rating = _xmpState.rating;
      if (_xmpState.touched.label) body.label = _xmpState.label;
      if (_xmpState.touched.title && el.xmpTitleInput) body.title = el.xmpTitleInput.value;
      if (_xmpState.touched.location && el.xmpLocationInput) body.location = el.xmpLocationInput.value;
      if (_xmpState.touched.description && el.xmpDescInput) body.description = el.xmpDescInput.value;
      if (_xmpState.addedTags.size > 0) body.add_tags = [..._xmpState.addedTags];
      if (_xmpState.removedTags.size > 0) body.remove_tags = [..._xmpState.removedTags];

      const hasAnyField = Object.keys(body).length > 1;
      if (!hasAnyField) {
        showToast("No changes to save.", "info");
        return;
      }
    }

    _xmpState.saving = true;
    if (el.btnXmpSave) {
      el.btnXmpSave.disabled = true;
      el.btnXmpSave.textContent = "Saving…";
    }
    try {
      const res = await apiFetch("/api/xmp/metadata", {
        method: "POST",
        body,
      });
      if (state) {
        if (typeof res?.can_undo === "boolean") state.canUndo = res.can_undo;
        if (typeof res?.undo_label === "string") state.undoLabel = res.undo_label;
      }
      if (typeof updateUndoRedoUI === "function") updateUndoRedoUI(res);
      closeXmpEditorModal();
      if (typeof onRefreshAfterSave === "function") {
        await onRefreshAfterSave([..._xmpState.paths]);
      }
      showToast("Saved XMP metadata (Ctrl+Z to undo).", "success", {
        actionLabel: res?.can_undo !== false ? "Undo" : undefined,
        onAction:
          res?.can_undo !== false && typeof runHistory === "function"
            ? () => runHistory("undo")
            : undefined,
      });
    } catch (err) {
      showToast(`Failed to save XMP metadata: ${err.message}`, "error");
    } finally {
      _xmpState.saving = false;
      if (el.btnXmpSave) {
        el.btnXmpSave.disabled = false;
        el.btnXmpSave.textContent = "Save to .xmp";
      }
    }
  }

  function bindEvents() {
    el.btnInspectorXmpQuick?.addEventListener("click", () => {
      const p = state?.focusedPath || state?.compareBPath || state?.compareAPath;
      openXmpEditorModal(p ? [p] : []);
    });
    el.btnXmpCloseX?.addEventListener("click", closeXmpEditorModal);
    el.btnXmpAutotag?.addEventListener("click", () => {
      const targetPaths = [...(_xmpState.paths || [])];
      if (!targetPaths.length) return;
      closeXmpEditorModal();
      if (typeof onOpenAutoTag === "function") onOpenAutoTag(targetPaths);
    });
    el.btnXmpCancel?.addEventListener("click", closeXmpEditorModal);
    el.btnXmpSave?.addEventListener("click", saveXmpEditorModal);
    el.xmpEditorModal?.addEventListener("click", (e) => {
      if (e.target === el.xmpEditorModal) closeXmpEditorModal();
    });
    el.xmpRatingStars?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-xmp-rating]");
      if (!btn) return;
      const val = Number(btn.dataset.xmpRating);
      _xmpState.rating = _xmpState.rating === val ? null : val;
      _xmpState.touched.rating = true;
      _syncXmpEditorControlsDom();
    });
    el.xmpLabelPicker?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-xmp-label]");
      if (!btn) return;
      _xmpState.label = btn.dataset.xmpLabel || "";
      _xmpState.touched.label = true;
      _syncXmpEditorControlsDom();
    });
    el.xmpTitleInput?.addEventListener("input", () => {
      _xmpState.touched.title = true;
    });
    el.xmpLocationInput?.addEventListener("input", () => {
      _xmpState.touched.location = true;
    });
    el.xmpDescInput?.addEventListener("input", () => {
      _xmpState.touched.description = true;
    });
    el.xmpTagsChips?.addEventListener("click", (e) => {
      const remBtn = e.target.closest("[data-xmp-remove-idx]");
      if (remBtn) {
        _removeTagAtIndex(Number(remBtn.dataset.xmpRemoveIdx));
        return;
      }
      const editBtn = e.target.closest("[data-xmp-edit-idx]");
      if (editBtn) {
        const idx = Number(editBtn.dataset.xmpEditIdx);
        const removed = _removeTagAtIndex(idx);
        if (removed && el.xmpTagAddInput) {
          el.xmpTagAddInput.value = _leafTag(removed) || removed;
          el.xmpTagAddInput.focus();
          el.xmpTagAddInput.select();
        }
      }
    });
    el.btnXmpTagAdd?.addEventListener("click", () => {
      if (!el.xmpTagAddInput) return;
      _addTagsFromRawInput(el.xmpTagAddInput.value);
      el.xmpTagAddInput.value = "";
      el.xmpTagAddInput.focus();
    });
    el.xmpTagAddInput?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === ",") {
        e.preventDefault();
        _addTagsFromRawInput(el.xmpTagAddInput.value);
        el.xmpTagAddInput.value = "";
      }
    });
  }

  return {
    openXmpEditorModal,
    closeXmpEditorModal,
    saveXmpEditorModal,
    bindEvents,
  };
}
