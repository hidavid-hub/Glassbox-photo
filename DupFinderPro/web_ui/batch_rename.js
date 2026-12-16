/**
 * DupFinder Pro — Batch Rename Modal Controller (Zero-Build ES Module)
 * Supports EXIF/Camera/Sequence template tokens, debounced live Before -> After preview,
 * Protected/Unchanged row flagging, and Ctrl+Z Undo integration.
 * Strict CSP compliant: zero inline handlers, zero native dialogs.
 */
import { apiFetch as defaultApiFetch, escapeHtml, getFileBasename } from "./utils.js";

const DEFAULT_TEMPLATE = "{YYYY}-{MM}-{DD}_{Orig}";
const PREVIEW_DEBOUNCE_MS = 200;

export function createBatchRenameController(options = {}) {
  const apiFetch = options.apiFetch || defaultApiFetch;
  const showToast = options.showToast || (() => {});
  const onUndoRedoUpdate = options.onUndoRedoUpdate || null;
  const onApplied = options.onApplied || null;

  const modal = document.getElementById("batch-rename-modal");
  const btnClose = document.getElementById("btn-batch-rename-close");
  const btnCancel = document.getElementById("btn-batch-rename-cancel");
  const countPill = document.getElementById("batch-rename-count-pill");
  const inputTemplate = document.getElementById("input-batch-rename-template");
  const inputSeq = document.getElementById("input-batch-rename-seq");
  const tokenChips = document.getElementById("batch-rename-token-chips");
  const summaryEl = document.getElementById("batch-rename-summary");
  const previewBody = document.getElementById("batch-rename-preview-body");
  const btnApply = document.getElementById("btn-batch-rename-apply");

  let targetPaths = [];
  let previewTimer = null;
  let previewReqSeq = 0;
  let applying = false;
  let readyCount = 0;

  function isOpen() {
    return Boolean(modal && !modal.classList.contains("hidden"));
  }

  function getTemplate() {
    return String(inputTemplate?.value ?? "").trim();
  }

  function getStartSeq() {
    const raw = Number.parseInt(String(inputSeq?.value ?? "1"), 10);
    return Number.isFinite(raw) && raw >= 0 ? raw : 1;
  }

  function setApplyEnabled(enabled) {
    if (!btnApply) return;
    btnApply.disabled = applying || !enabled;
  }

  function renderLoadingRow(message) {
    if (!previewBody) return;
    previewBody.innerHTML = `<tr><td colspan="4" class="batch-rename-empty-cell">${escapeHtml(message)}</td></tr>`;
  }

  function normalizePreviewRow(row) {
    const oldPath = String(row?.old_path || row?.path || row?.src || "");
    const newPath = String(row?.new_path || row?.dst || row?.target_path || "");
    const oldName = String(row?.old_name || row?.before || row?.original_name || getFileBasename(oldPath) || "—");
    const newName = String(row?.new_name || row?.after || row?.target_name || getFileBasename(newPath) || oldName);
    const rawStatus = String(row?.status || "").trim().toLowerCase();
    const reason = String(row?.reason || row?.error || row?.message || "").trim();

    let kind = "ready";
    let label = "Rename";
    if (row?.protected || rawStatus === "protected") {
      kind = "protected";
      label = "Protected";
    } else if (
      row?.error ||
      row?.conflict ||
      rawStatus === "error" ||
      rawStatus === "conflict" ||
      rawStatus === "missing" ||
      rawStatus === "invalid"
    ) {
      kind = "error";
      label = rawStatus === "conflict" ? "Conflict" : rawStatus === "missing" ? "Missing" : "Skipped";
    } else if (row?.unchanged || rawStatus === "unchanged" || rawStatus === "same" || oldName === newName) {
      kind = "unchanged";
      label = "Unchanged";
    }

    return { oldPath, newPath, oldName, newName, kind, label, reason };
  }

  function renderPreviewRows(rows) {
    if (!previewBody) return;
    if (!rows.length) {
      readyCount = 0;
      setApplyEnabled(false);
      if (summaryEl) summaryEl.textContent = "No files to preview.";
      renderLoadingRow("No files selected.");
      return;
    }

    let renameCnt = 0;
    let unchangedCnt = 0;
    let protectedCnt = 0;
    let errorCnt = 0;

    const html = rows
      .map((raw) => {
        const r = normalizePreviewRow(raw);
        if (r.kind === "ready") renameCnt++;
        else if (r.kind === "unchanged") unchangedCnt++;
        else if (r.kind === "protected") protectedCnt++;
        else errorCnt++;

        const rowCls =
          r.kind === "protected"
            ? "is-protected"
            : r.kind === "unchanged"
              ? "is-unchanged"
              : r.kind === "error"
                ? "is-error"
                : "is-ready";
        const badgeTitle = r.reason ? ` title="${escapeHtml(r.reason)}"` : "";
        return `<tr class="batch-rename-row ${rowCls}">
          <td class="batch-rename-cell-name" title="${escapeHtml(r.oldPath || r.oldName)}">${escapeHtml(r.oldName)}</td>
          <td class="batch-rename-cell-arrow" aria-hidden="true">&rarr;</td>
          <td class="batch-rename-cell-name batch-rename-cell-after" title="${escapeHtml(r.newPath || r.newName)}">${escapeHtml(r.newName)}</td>
          <td class="batch-rename-cell-status"><span class="batch-rename-status ${rowCls}"${badgeTitle}>${escapeHtml(r.label)}</span></td>
        </tr>`;
      })
      .join("");

    previewBody.innerHTML = html;
    readyCount = renameCnt;
    setApplyEnabled(renameCnt > 0);

    if (summaryEl) {
      const parts = [`${renameCnt} will rename`];
      if (unchangedCnt > 0) parts.push(`${unchangedCnt} unchanged`);
      if (protectedCnt > 0) parts.push(`${protectedCnt} protected`);
      if (errorCnt > 0) parts.push(`${errorCnt} skipped`);
      summaryEl.textContent = parts.join(" · ");
    }
  }

  async function fetchPreview() {
    if (!isOpen() || !targetPaths.length) return;
    const template = getTemplate();
    if (!template) {
      readyCount = 0;
      setApplyEnabled(false);
      if (summaryEl) summaryEl.textContent = "Enter a filename template to preview.";
      renderLoadingRow("Template cannot be empty.");
      return;
    }

    const reqId = ++previewReqSeq;
    const startSeq = getStartSeq();
    if (summaryEl) summaryEl.textContent = "Generating preview…";
    try {
      const res = await apiFetch("/api/actions/batch-rename/preview", {
        method: "POST",
        body: { paths: targetPaths, template, start_seq: startSeq },
      });
      if (reqId !== previewReqSeq || !isOpen()) return;
      const rows = Array.isArray(res?.items)
        ? res.items
        : Array.isArray(res?.preview)
          ? res.preview
          : Array.isArray(res?.rows)
            ? res.rows
            : [];
      renderPreviewRows(rows);
    } catch (err) {
      if (reqId !== previewReqSeq || !isOpen()) return;
      readyCount = 0;
      setApplyEnabled(false);
      if (summaryEl) summaryEl.textContent = `Preview failed: ${err.message}`;
      renderLoadingRow(`Preview unavailable (${err.message})`);
    }
  }

  function schedulePreview() {
    clearTimeout(previewTimer);
    previewTimer = window.setTimeout(() => {
      fetchPreview();
    }, PREVIEW_DEBOUNCE_MS);
  }

  function insertToken(token) {
    if (!inputTemplate || !token) return;
    const cur = inputTemplate.value;
    const start = typeof inputTemplate.selectionStart === "number" ? inputTemplate.selectionStart : cur.length;
    const end = typeof inputTemplate.selectionEnd === "number" ? inputTemplate.selectionEnd : cur.length;
    const next = cur.slice(0, start) + token + cur.slice(end);
    inputTemplate.value = next;
    const caret = start + token.length;
    inputTemplate.focus();
    try {
      inputTemplate.setSelectionRange(caret, caret);
    } catch {
      // ignore if input cannot set selection range
    }
    schedulePreview();
  }

  async function applyRename() {
    if (applying || !targetPaths.length || readyCount <= 0) return;
    const template = getTemplate();
    if (!template) {
      showToast("Enter a filename template first.", "warning");
      return;
    }
    const startSeq = getStartSeq();
    applying = true;
    if (btnApply) {
      btnApply.disabled = true;
      btnApply.textContent = "Renaming…";
    }
    try {
      const res = await apiFetch("/api/actions/batch-rename/apply", {
        method: "POST",
        body: { paths: targetPaths, template, start_seq: startSeq },
      });
      if (res && onUndoRedoUpdate) {
        onUndoRedoUpdate(res);
      }
      const renamedCount = Number(res?.renamed_count ?? res?.renamed ?? res?.count ?? readyCount);
      const skippedCount = Number(res?.skipped_count ?? res?.skipped ?? 0);
      const suffix = skippedCount > 0 ? ` (${skippedCount} skipped)` : "";
      showToast(
        `Renamed ${renamedCount} file${renamedCount === 1 ? "" : "s"}${suffix} — press Ctrl+Z to Undo.`,
        renamedCount > 0 ? "success" : "info"
      );
      close();
      if (onApplied) {
        await onApplied(res);
      }
    } catch (err) {
      showToast(`Batch rename failed: ${err.message}`, "error");
    } finally {
      applying = false;
      if (btnApply) {
        btnApply.textContent = "Rename Files (Ctrl+Z Undo)";
        btnApply.disabled = readyCount <= 0;
      }
    }
  }

  function open(paths) {
    if (!modal) return;
    const seen = new Set();
    const clean = [];
    for (const p of Array.isArray(paths) ? paths : []) {
      const s = String(p || "").trim();
      if (!s) continue;
      const key = s.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      clean.push(s);
    }
    if (!clean.length) {
      showToast("Select one or more files first to Batch Rename.", "warning");
      return;
    }

    targetPaths = clean;
    readyCount = 0;
    if (countPill) {
      countPill.textContent = `${clean.length} file${clean.length === 1 ? "" : "s"}`;
    }
    if (inputTemplate && !inputTemplate.value.trim()) {
      inputTemplate.value = DEFAULT_TEMPLATE;
    }
    if (inputSeq && (inputSeq.value === "" || Number.isNaN(Number(inputSeq.value)))) {
      inputSeq.value = "1";
    }
    setApplyEnabled(false);
    renderLoadingRow("Loading rename preview…");
    modal.classList.remove("hidden");
    inputTemplate?.focus();
    fetchPreview();
  }

  function close() {
    clearTimeout(previewTimer);
    previewTimer = null;
    previewReqSeq++;
    modal?.classList.add("hidden");
  }

  function bindEvents() {
    btnClose?.addEventListener("click", close);
    btnCancel?.addEventListener("click", close);
    modal?.addEventListener("click", (e) => {
      if (e.target === modal) close();
    });

    inputTemplate?.addEventListener("input", schedulePreview);
    inputSeq?.addEventListener("input", schedulePreview);
    inputSeq?.addEventListener("change", schedulePreview);

    tokenChips?.addEventListener("click", (e) => {
      const chip = e.target.closest("[data-rename-token]");
      if (!chip) return;
      insertToken(chip.dataset.renameToken || "");
    });

    btnApply?.addEventListener("click", () => {
      applyRename();
    });
  }

  return {
    open,
    close,
    isOpen,
    bindEvents,
  };
}
