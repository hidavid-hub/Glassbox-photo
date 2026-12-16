/**
 * DupFinder Pro — Reverse Face Search ("Find Person by Photo…") Controller (Zero-Build ES Module)
 */
import {
  apiFetch as defaultApiFetch,
  escapeHtml as defaultEscapeHtml,
  getFileBasename as defaultGetFileBasename,
  showToast as defaultShowToast,
} from "./utils.js";

export function createReverseFaceController({
  el,
  apiFetch = defaultApiFetch,
  showToast = defaultShowToast,
  escapeHtml = defaultEscapeHtml,
  getFileBasename = defaultGetFileBasename,
  onOpenInLibrary = null,
  onPeopleUpdated = null,
}) {
  const _revFaceState = {
    imageB64: null,
    selectedFaceIndex: null,
    threshold: 0.42,
    matches: [],
    bestPerson: null,
    busy: false,
  };

  function openReverseFaceModal() {
    if (!el.reverseFaceModal) return;
    el.reverseFaceModal.classList.remove("hidden");
    if (el.revFaceThreshold) el.revFaceThreshold.value = String(_revFaceState.threshold);
    if (el.revFaceThresholdVal) {
      el.revFaceThresholdVal.textContent = _revFaceState.threshold.toFixed(2);
    }
  }

  function closeReverseFaceModal() {
    el.reverseFaceModal?.classList.add("hidden");
  }

  function _handleReverseFaceFile(file) {
    if (!file) return;
    if (!String(file.type || "").startsWith("image/")) {
      showToast("Please select a valid image file.", "warning");
      return;
    }
    const reader = new FileReader();
    reader.addEventListener("load", () => {
      const dataUrl = String(reader.result || "");
      if (!dataUrl) return;
      _revFaceState.imageB64 = dataUrl;
      _revFaceState.selectedFaceIndex = null;
      runReverseFaceSearch({ faceIndex: null });
    });
    reader.addEventListener("error", () => {
      showToast("Could not read reference image file.", "error");
    });
    reader.readAsDataURL(file);
  }

  async function runReverseFaceSearch({ faceIndex = null } = {}) {
    if (!_revFaceState.imageB64 || _revFaceState.busy) return;
    _revFaceState.busy = true;
    _revFaceState.selectedFaceIndex = faceIndex;
    el.revFacePicker?.classList.add("hidden");
    if (el.revFaceResults) {
      el.revFaceResults.innerHTML = `<div class="empty-state compact"><p>Searching indexed faces locally&hellip;</p></div>`;
    }
    try {
      const res = await apiFetch("/api/people/reverse-search", {
        method: "POST",
        body: {
          image_b64: _revFaceState.imageB64,
          face_index: faceIndex,
          threshold: _revFaceState.threshold,
        },
      });
      if (res?.needs_face_selection && Array.isArray(res?.faces) && res.faces.length > 0) {
        renderReverseFacePicker(res.faces);
        if (el.revFaceResults) el.revFaceResults.innerHTML = "";
        return;
      }
      _revFaceState.matches = Array.isArray(res?.matches) ? res.matches : [];
      _revFaceState.bestPerson = res?.best_person || null;
      renderReverseFaceResults(res);
    } catch (err) {
      if (el.revFaceResults) {
        el.revFaceResults.innerHTML = `<div class="empty-state compact"><h3>Search Failed</h3><p>${escapeHtml(err.message)}</p></div>`;
      }
      showToast(`Reverse face search failed: ${err.message}`, "error");
    } finally {
      _revFaceState.busy = false;
    }
  }

  function renderReverseFacePicker(faces) {
    if (!el.revFacePicker) return;
    el.revFacePicker.classList.remove("hidden");
    const cards = faces
      .map((f, i) => {
        const fIdx = Number(f?.face_index ?? i);
        const crop = String(f?.crop_data_url || "");
        return `
          <button type="button" class="rev-face-crop-btn" data-rev-face-idx="${fIdx}" title="Search using Face #${fIdx + 1}">
            ${crop ? `<img class="rev-face-crop-img" src="${escapeHtml(crop)}" alt="Face ${fIdx + 1}" />` : ""}
            <span>Face #${fIdx + 1}</span>
          </button>
        `;
      })
      .join("");
    el.revFacePicker.innerHTML = `
      <div class="rev-face-picker-head">Multiple faces detected &mdash; click the person you want to find:</div>
      <div class="rev-face-picker-grid">${cards}</div>
    `;
    el.revFacePicker.querySelectorAll("[data-rev-face-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        runReverseFaceSearch({ faceIndex: Number(btn.dataset.revFaceIdx) });
      });
    });
  }

  function renderReverseFaceResults(res) {
    if (!el.revFaceResults) return;
    const matches = Array.isArray(res?.matches) ? res.matches : [];
    const best = res?.best_person || null;
    const queryCrop = String(res?.query_crop_data_url || "");
    const total = Number(res?.total_matches ?? matches.length);

    const bestPill = best?.name
      ? `<span class="pill pill-meta" title="Closest known person in People Manager">Best match: <strong>${escapeHtml(best.name)}</strong> (${Math.round(Number(best.similarity_pct || 0))}%)</span>`
      : `<span class="pill">Unknown Person</span>`;

    const saveBarHtml =
      matches.length > 0
        ? `
          <div class="rev-face-save-bar">
            <input type="text" class="input-text input-compact" id="rev-face-save-name" placeholder="Name this person (e.g. Lisa)..." value="${escapeHtml(best?.name || "")}" maxlength="80" autocomplete="off" />
            <button type="button" class="btn btn-primary btn-xs" id="btn-rev-face-save">Save as New Person</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-rev-face-survey">Open in Survey</button>
          </div>
        `
        : "";

    const gridHtml =
      matches.length > 0
        ? `
          <div class="rev-face-results-grid">
            ${matches
              .map((m, idx) => {
                const p = String(m?.path || "");
                const name = m?.filename || getFileBasename(p);
                const pct = Math.round(
                  Number(m?.similarity_pct ?? Number(m?.similarity || 0) * 100)
                );
                const tileUrl = `/api/survey/tile?path=${encodeURIComponent(p)}&size=260`;
                const personPill = m?.matched_person_name
                  ? `<span class="grid-card-pill is-person">${escapeHtml(m.matched_person_name)}</span>`
                  : "";
                return `
                  <article class="rev-face-card" data-rev-match-idx="${idx}" title="${escapeHtml(p)}">
                    <div class="rev-face-card-media">
                      <span class="grid-card-top-right">
                        <span class="grid-card-pill is-sim">${pct}%</span>
                        ${personPill}
                      </span>
                      <img class="rev-face-card-img" src="${escapeHtml(tileUrl)}" loading="lazy" alt="${escapeHtml(name)}" data-img-fallback="hide" />
                    </div>
                    <div class="rev-face-card-name">${escapeHtml(name)}</div>
                  </article>
                `;
              })
              .join("")}
          </div>
        `
        : `<div class="empty-state compact"><p>No matching faces found at threshold ${_revFaceState.threshold.toFixed(2)}. Try lowering the similarity threshold.</p></div>`;

    el.revFaceResults.innerHTML = `
      <div class="rev-face-results-head">
        <div class="rev-face-query-summary">
          ${queryCrop ? `<img class="rev-face-query-thumb" src="${escapeHtml(queryCrop)}" alt="Query face" />` : ""}
          <div>
            <div class="rev-face-count"><strong>${total.toLocaleString()}</strong> matching photo${total === 1 ? "" : "s"}</div>
            ${bestPill}
          </div>
        </div>
        ${saveBarHtml}
      </div>
      ${gridHtml}
    `;

    el.revFaceResults.querySelector("#btn-rev-face-survey")?.addEventListener("click", () => {
      const paths = matches.map((m) => m?.path).filter(Boolean).slice(0, 36);
      if (paths.length) {
        closeReverseFaceModal();
        if (typeof onOpenInLibrary === "function") {
          onOpenInLibrary(paths, `Reverse Face Search (${paths.length} matches)`);
        }
      }
    });

    el.revFaceResults.querySelector("#btn-rev-face-save")?.addEventListener("click", async () => {
      const inp = el.revFaceResults.querySelector("#rev-face-save-name");
      const cleanName = String(inp?.value || "").trim();
      if (!cleanName) {
        showToast("Enter a person name first.", "warning");
        inp?.focus();
        return;
      }
      const paths = matches.map((m) => m?.path).filter(Boolean);
      if (!paths.length) return;
      try {
        const saved = await apiFetch("/api/people/reverse-search/save", {
          method: "POST",
          body: { name: cleanName, paths, merge_person_id: null },
        });
        showToast(
          `Saved "${saved?.name || cleanName}" across ${Number(saved?.assigned_count ?? paths.length)} photo(s).`,
          "success"
        );
        if (typeof onPeopleUpdated === "function") {
          await onPeopleUpdated(saved);
        }
      } catch (err) {
        showToast(`Failed to save person: ${err.message}`, "error");
      }
    });

    el.revFaceResults.querySelectorAll("[data-rev-match-idx]").forEach((card) => {
      card.addEventListener("click", () => {
        const idx = Number(card.dataset.revMatchIdx);
        const start = Math.max(0, idx - 2);
        const paths = matches
          .slice(start, start + 9)
          .map((m) => m?.path)
          .filter(Boolean);
        if (paths.length) {
          closeReverseFaceModal();
          if (typeof onOpenInLibrary === "function") {
            onOpenInLibrary(paths, "Reverse Face Search");
          }
        }
      });
    });
  }

  function bindEvents() {
    el.btnRevFaceCloseX?.addEventListener("click", closeReverseFaceModal);
    el.btnRevFaceClose?.addEventListener("click", closeReverseFaceModal);
    el.reverseFaceModal?.addEventListener("click", (e) => {
      if (e.target === el.reverseFaceModal) closeReverseFaceModal();
    });
    el.revFaceDropzone?.addEventListener("click", () => el.revFaceFileInput?.click());
    el.revFaceDropzone?.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        el.revFaceFileInput?.click();
      }
    });
    el.revFaceFileInput?.addEventListener("change", () => {
      const f = el.revFaceFileInput.files?.[0];
      if (f) _handleReverseFaceFile(f);
      el.revFaceFileInput.value = "";
    });
    el.revFaceDropzone?.addEventListener("dragover", (e) => {
      e.preventDefault();
      el.revFaceDropzone.classList.add("is-dragover");
    });
    el.revFaceDropzone?.addEventListener("dragleave", () => {
      el.revFaceDropzone.classList.remove("is-dragover");
    });
    el.revFaceDropzone?.addEventListener("drop", (e) => {
      e.preventDefault();
      el.revFaceDropzone.classList.remove("is-dragover");
      const f = e.dataTransfer?.files?.[0];
      if (f) _handleReverseFaceFile(f);
    });
    el.revFaceThreshold?.addEventListener("input", () => {
      const v = Number(el.revFaceThreshold.value) || 0.42;
      _revFaceState.threshold = Math.round(v * 100) / 100;
      if (el.revFaceThresholdVal) {
        el.revFaceThresholdVal.textContent = _revFaceState.threshold.toFixed(2);
      }
    });
    el.revFaceThreshold?.addEventListener("change", () => {
      if (_revFaceState.imageB64) {
        runReverseFaceSearch({ faceIndex: _revFaceState.selectedFaceIndex });
      }
    });
  }

  return {
    openReverseFaceModal,
    closeReverseFaceModal,
    bindEvents,
  };
}
