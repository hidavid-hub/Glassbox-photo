/**
 * DupFinder Pro — Virtual Collections / Smart Albums Modal Controller (Zero-Build ES Module)
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  showToast as defaultShowToast,
} from "./utils.js";

export function createAlbumsModalController({
  el,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  escapeHtml = defaultEscapeHtml,
  getActiveQuerySnapshot = null,
  onSaved = null,
}) {
  const _albumModalState = {
    mode: "manual", // "manual" | "smart" | "add"
    paths: [],
    query: {},
    saving: false,
  };

  function closeAlbumModal() {
    el.albumModal?.classList.add("hidden");
  }

  async function openAlbumModal({ mode = "manual", paths = [], query = null } = {}) {
    if (!el.albumModal) return;
    _albumModalState.mode = mode;
    _albumModalState.paths = Array.isArray(paths) ? paths.filter(Boolean) : [];
    _albumModalState.query =
      query && typeof query === "object"
        ? query
        : typeof getActiveQuerySnapshot === "function"
          ? getActiveQuerySnapshot() || {}
          : {};

    if (el.inputAlbumName) el.inputAlbumName.value = "";
    if (el.selectAlbumExisting) {
      el.selectAlbumExisting.innerHTML = `<option value="">&mdash; Or create a new album below &mdash;</option>`;
    }

    if (mode === "smart") {
      if (el.albumModalTitle) el.albumModalTitle.textContent = "Save Smart Album";
      if (el.albumModalSubtitle) {
        el.albumModalSubtitle.textContent =
          "Smart Albums dynamically update whenever new photos match your active filters.";
      }
      el.albumExistingWrap?.classList.add("hidden");
      const parts = [];
      for (const [k, v] of Object.entries(_albumModalState.query)) {
        if (k === "root_id" && Array.isArray(_albumModalState.query.root_ids) && _albumModalState.query.root_ids.length > 0) {
          continue;
        }
        if (k === "root_ids" && Array.isArray(v)) {
          parts.push(`Folders (${v.length})`);
        } else if (k === "survey_mark" && v === "winner") {
          parts.push("★ Winners");
        } else if (k === "edited_only" && v) {
          parts.push("Edited");
        } else if (k === "semantic" && v) {
          parts.push("AI Search");
        } else if (k === "min_rating") {
          parts.push(`${v}★+`);
        } else {
          parts.push(`${k}=${v}`);
        }
      }
      if (el.albumSummaryBox) {
        el.albumSummaryBox.classList.remove("hidden");
        el.albumSummaryBox.textContent = parts.length
          ? `Active filters: ${parts.join(" · ")}`
          : "No active filters (will include all Library photos).";
      }
      if (el.btnAlbumSave) el.btnAlbumSave.textContent = "Save Smart Album";
    } else if (mode === "add") {
      if (el.albumModalTitle) el.albumModalTitle.textContent = "Add to Album";
      if (el.albumModalSubtitle) {
        const n = _albumModalState.paths.length;
        el.albumModalSubtitle.textContent = `Add ${n} photo${n === 1 ? "" : "s"} to an existing manual album or create a new one.`;
      }
      el.albumExistingWrap?.classList.remove("hidden");
      el.albumSummaryBox?.classList.add("hidden");
      if (el.btnAlbumSave) el.btnAlbumSave.textContent = "Add to Album";
      try {
        const data = await apiFetch("/api/library/collections");
        const manual = (Array.isArray(data?.collections) ? data.collections : []).filter(
          (c) => String(c?.kind || "").toLowerCase() !== "smart"
        );
        if (el.selectAlbumExisting) {
          el.selectAlbumExisting.innerHTML =
            `<option value="">&mdash; Or create a new album below &mdash;</option>` +
            manual
              .map(
                (c) =>
                  `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)} (${Number(c.item_count || 0)})</option>`
              )
              .join("");
        }
      } catch {
        // ignore
      }
    } else {
      if (el.albumModalTitle) el.albumModalTitle.textContent = "New Manual Album";
      if (el.albumModalSubtitle) {
        const n = _albumModalState.paths.length;
        el.albumModalSubtitle.textContent =
          n > 0
            ? `Create a virtual album containing ${n} selected photo${n === 1 ? "" : "s"} (files stay untouched on disk).`
            : "Create an empty virtual album (you can right-click photos later to add them).";
      }
      el.albumExistingWrap?.classList.add("hidden");
      el.albumSummaryBox?.classList.add("hidden");
      if (el.btnAlbumSave) el.btnAlbumSave.textContent = "Create Album";
    }

    el.albumModal.classList.remove("hidden");
    el.inputAlbumName?.focus();
  }

  async function saveAlbumModal() {
    if (_albumModalState.saving) return;
    const existingId =
      _albumModalState.mode === "add" ? String(el.selectAlbumExisting?.value || "").trim() : "";
    const cleanName = String(el.inputAlbumName?.value || "").trim();

    if (!existingId && !cleanName) {
      showToast("Please enter an album name or choose an existing album.", "warning");
      el.inputAlbumName?.focus();
      return;
    }

    _albumModalState.saving = true;
    if (el.btnAlbumSave) el.btnAlbumSave.disabled = true;
    try {
      if (existingId) {
        const res = await apiFetch(
          `/api/library/collections/${encodeURIComponent(existingId)}/items`,
          {
            method: "POST",
            body: { paths: _albumModalState.paths },
          }
        );
        showToast(
          `Added ${Number(res?.added ?? _albumModalState.paths.length)} photo(s) to album.`,
          "success"
        );
      } else if (_albumModalState.mode === "smart") {
        await apiFetch("/api/library/collections", {
          method: "POST",
          body: { name: cleanName, kind: "smart", query: _albumModalState.query, paths: [] },
        });
        showToast(`Saved Smart Album "${cleanName}".`, "success");
      } else {
        await apiFetch("/api/library/collections", {
          method: "POST",
          body: { name: cleanName, kind: "manual", query: {}, paths: _albumModalState.paths },
        });
        showToast(`Created album "${cleanName}".`, "success");
      }
      closeAlbumModal();
      if (typeof onSaved === "function") await onSaved();
    } catch (err) {
      showToast(`Album action failed: ${err.message}`, "error");
    } finally {
      _albumModalState.saving = false;
      if (el.btnAlbumSave) el.btnAlbumSave.disabled = false;
    }
  }

  function bindEvents() {
    el.btnAlbumCloseX?.addEventListener("click", closeAlbumModal);
    el.btnAlbumCancel?.addEventListener("click", closeAlbumModal);
    el.btnAlbumSave?.addEventListener("click", saveAlbumModal);
    el.albumModal?.addEventListener("click", (e) => {
      if (e.target === el.albumModal) closeAlbumModal();
    });
    el.inputAlbumName?.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        saveAlbumModal();
      }
    });
  }

  return {
    openAlbumModal,
    closeAlbumModal,
    saveAlbumModal,
    bindEvents,
  };
}
