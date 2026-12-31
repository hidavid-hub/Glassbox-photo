/**
 * GlassBox Photo — Import-Check Wizard & Paste-Folders UI Controller (extracted from web_ui/app.js in v9.14.29)
 * Zero-Build Vanilla ES Module — Strict CSP compliant.
 */
import { apiFetch, showToast } from "/static/utils.js";

export function createImportCheckController({
  state,
  el,
  closeRecentFoldersPopover,
  renderFolders,
  updateModeUI,
  startScan,
}) {
  function openImportCheckModal() {
    if (!el.importCheckModal || state.scanning) return;
    closeRecentFoldersPopover();
    const exactRadio = document.getElementById("import-check-mode-exact");
    if (exactRadio && !document.querySelector('input[name="import-check-mode"]:checked')) {
      exactRadio.checked = true;
    }
    el.importCheckModal.classList.remove("hidden");
    el.inputImportNewFolder?.focus();
  }

  function closeImportCheckModal() {
    if (!el.importCheckModal) return;
    el.importCheckModal.classList.add("hidden");
  }

  function getImportCheckMode() {
    const checked = document.querySelector('input[name="import-check-mode"]:checked');
    return checked?.value === "similar" ? "similar" : "exact";
  }

  async function browseImportCheckFolder(inputEl) {
    if (!inputEl) return;
    try {
      const res = await apiFetch("/api/dialog/folder", { method: "POST" });
      if (res?.path) {
        inputEl.value = res.path;
        inputEl.focus();
      }
    } catch (err) {
      showToast(`Could not open folder picker: ${err.message}`, "error");
    }
  }

  async function startImportCheck() {
    if (state.scanning) return;
    const cleanPath = (val) => String(val || "").trim().replace(/^["']+|["']+$/g, "").trim();
    const newFolder = cleanPath(el.inputImportNewFolder?.value);
    const archiveFolder = cleanPath(el.inputImportArchiveFolder?.value);

    if (!newFolder) {
      showToast("Please select a New Import Folder.", "warning");
      el.inputImportNewFolder?.focus();
      return;
    }
    if (!archiveFolder) {
      showToast("Please select a Protected Master Archive folder.", "warning");
      el.inputImportArchiveFolder?.focus();
      return;
    }
    if (newFolder.toLowerCase() === archiveFolder.toLowerCase()) {
      showToast("New Import Folder and Master Archive must be different folders.", "warning");
      el.inputImportArchiveFolder?.focus();
      return;
    }

    try {
      if (el.btnImportCheckStart) el.btnImportCheckStart.disabled = true;
      const res = await apiFetch("/api/folders/validate", {
        method: "POST",
        body: { paths: [newFolder, archiveFolder] },
      });
      const valid = Array.isArray(res?.valid) ? res.valid : [];
      const invalid = Array.isArray(res?.invalid) ? res.invalid : [];

      if (invalid.length > 0 || valid.length < 2) {
        const bad = invalid[0] || (valid.length < 1 ? newFolder : archiveFolder);
        showToast(`Invalid folder path: ${bad}`, "error");
        if (bad === newFolder) {
          el.inputImportNewFolder?.focus();
        } else {
          el.inputImportArchiveFolder?.focus();
        }
        return;
      }

      const validNew = valid[0];
      const validArchive = valid[1];
      const selectedMode = getImportCheckMode();

      state.folders = [validNew, validArchive];
      state.protectedFolders.clear();
      state.protectedFolders.add(validArchive);
      renderFolders();
      updateModeUI(selectedMode);
      closeImportCheckModal();
      showToast("Import Check started — Master Archive is 🔒 Protected", "success");
      await startScan();
    } catch (err) {
      showToast(`Folder validation failed: ${err.message}`, "error");
    } finally {
      if (el.btnImportCheckStart) el.btnImportCheckStart.disabled = false;
    }
  }

  function togglePasteFolderBox(forceOpen = null) {
    if (!el.pasteFolderBox || !el.btnTogglePasteFolder) return;
    const shouldOpen = forceOpen !== null ? Boolean(forceOpen) : el.pasteFolderBox.classList.contains("hidden");
    el.pasteFolderBox.classList.toggle("hidden", !shouldOpen);
    el.btnTogglePasteFolder.classList.toggle("active", shouldOpen);
    el.btnTogglePasteFolder.setAttribute("aria-expanded", String(shouldOpen));
    if (shouldOpen) {
      el.inputPasteFolder?.focus();
    }
  }

  async function submitPastedFolders() {
    if (!el.inputPasteFolder || state.scanning) return;
    const rawText = el.inputPasteFolder.value || "";
    const lines = [
      ...new Set(
        rawText
          .split(/\r?\n/)
          .map((line) => line.trim().replace(/^["']+|["']+$/g, "").trim())
          .filter(Boolean)
      ),
    ];
    if (!lines.length) {
      el.inputPasteFolder.focus();
      return;
    }

    try {
      if (el.btnSubmitPasteFolder) el.btnSubmitPasteFolder.disabled = true;
      const res = await apiFetch("/api/folders/validate", {
        method: "POST",
        body: { paths: lines },
      });
      const valid = Array.isArray(res?.valid) ? res.valid : [];
      const invalid = Array.isArray(res?.invalid) ? res.invalid : [];

      let addedCount = 0;
      for (const folder of valid) {
        if (folder && !state.folders.includes(folder)) {
          state.folders.push(folder);
          addedCount++;
        }
      }
      if (addedCount > 0) {
        renderFolders();
        el.sessionBanner?.classList.add("hidden");
      }

      if (invalid.length === 0) {
        el.inputPasteFolder.value = "";
        togglePasteFolderBox(false);
        if (addedCount > 0) {
          showToast(`Added ${addedCount} folder${addedCount === 1 ? "" : "s"}.`, "success");
        } else {
          showToast("Folder(s) already in scan list.", "info");
        }
      } else {
        el.inputPasteFolder.value = invalid.join("\n");
        el.inputPasteFolder.focus();
        if (addedCount > 0) {
          showToast(
            `Added ${addedCount} folder(s) · ${invalid.length} invalid path(s): ${invalid[0]}`,
            "warning"
          );
        } else {
          showToast(
            `Invalid folder path: ${invalid[0]}${invalid.length > 1 ? ` (+${invalid.length - 1} more)` : ""}`,
            "error"
          );
        }
      }
    } catch (err) {
      showToast(`Folder validation failed: ${err.message}`, "error");
    } finally {
      if (el.btnSubmitPasteFolder && !state.scanning) {
        el.btnSubmitPasteFolder.disabled = false;
      }
    }
  }

  return {
    openImportCheckModal,
    closeImportCheckModal,
    getImportCheckMode,
    browseImportCheckFolder,
    startImportCheck,
    togglePasteFolderBox,
    submitPastedFolders,
  };
}
