/**
 * DupFinder Pro — Smart Photobook & 300 DPI Print Sequencer Modal
 * Zero-Build Vanilla ES Module — Strict CSP compliant (zero inline event handlers, zero window.alert/confirm/prompt).
 */

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeHexColor(c) {
  const s = String(c || "").trim();
  return /^#[0-9a-fA-F]{3,8}$/.test(s) ? s : "#64748b";
}

function getBasename(p) {
  const s = String(p || "");
  const idx = Math.max(s.lastIndexOf("/"), s.lastIndexOf("\\"));
  return idx >= 0 ? s.slice(idx + 1) : s;
}

function formatLayoutLabel(layout) {
  const raw = String(layout || "pair").toLowerCase();
  if (raw === "cover") return "Cover";
  if (raw === "hero") return "Hero";
  return "Pair";
}

function formatTempLabel(temp) {
  const raw = String(temp || "neutral").toLowerCase();
  if (raw === "warm") return "Warm";
  if (raw === "cool") return "Cool";
  return "Neutral";
}

export function createPhotobookModal(deps) {
  const {
    modalEl,
    bodyEl,
    summaryPillEl,
    btnResequenceEl,
    btnExportEl,
    btnCloseXEl,
    btnCloseEl,
    apiFetch,
    showToast,
    onUndoRedoUpdate,
  } = deps;

  let spreads = [];
  let loading = false;
  let exporting = false;
  let dragSrcIndex = null;

  function _collectOrderedPaths() {
    const out = [];
    for (const sp of spreads) {
      for (const ph of sp?.photos || []) {
        if (ph?.path) out.push(ph.path);
      }
    }
    return out;
  }

  function _countStats() {
    let photoCount = 0;
    let warnCount = 0;
    for (const sp of spreads) {
      for (const ph of sp?.photos || []) {
        photoCount++;
        const pr = ph?.print || {};
        if (pr.crop_warning || pr.highlight_warning || pr.shadow_warning) {
          warnCount++;
        }
      }
    }
    return { photoCount, spreadCount: spreads.length, warnCount };
  }

  function _updateFooterControls() {
    const { photoCount, spreadCount, warnCount } = _countStats();
    if (summaryPillEl) {
      if (loading) {
        summaryPillEl.textContent = "Sequencing…";
      } else {
        const warnPart = warnCount > 0 ? ` · ${warnCount} print warning${warnCount === 1 ? "" : "s"}` : "";
        summaryPillEl.textContent = `${photoCount} photo${photoCount === 1 ? "" : "s"} · ${spreadCount} spread${spreadCount === 1 ? "" : "s"}${warnPart}`;
      }
    }
    if (btnResequenceEl) {
      btnResequenceEl.disabled = loading || exporting || photoCount < 2;
    }
    if (btnExportEl) {
      btnExportEl.disabled = loading || exporting || photoCount === 0;
      btnExportEl.textContent = exporting ? "Exporting…" : "Export Numbered Sequence (001_…)";
    }
  }

  function _render() {
    if (!bodyEl) return;
    _updateFooterControls();

    if (loading) {
      bodyEl.innerHTML = `
        <div class="photobook-loading" role="status" aria-live="polite">
          <span class="autotag-spinner" aria-hidden="true"></span>
          <span>Sequencing color-harmonized spreads &amp; checking 300 DPI print readiness&hellip;</span>
        </div>
      `;
      return;
    }

    if (!spreads.length) {
      bodyEl.innerHTML = `
        <div class="empty-state compact">
          <h3>No Photos in Photobook</h3>
          <p>Select 2 or more photos in Library (or choose an Album) to sequence double-page spreads.</p>
        </div>
      `;
      return;
    }

    const spreadsHtml = spreads
      .map((sp, spIdx) => {
        const photos = Array.isArray(sp.photos) ? sp.photos : [];
        const layoutLbl = formatLayoutLabel(sp.layout);
        const tempLbl = formatTempLabel(sp.palette_temp);
        const harmonyPct =
          typeof sp.harmony_score === "number" && Number.isFinite(sp.harmony_score)
            ? Math.round(sp.harmony_score <= 1 ? sp.harmony_score * 100 : sp.harmony_score)
            : null;
        const harmonyHtml =
          harmonyPct !== null ? `<span class="pill pill-sim">Harmony ${harmonyPct}%</span>` : "";

        const swapBtnHtml =
          photos.length === 2
            ? `<button type="button" class="btn btn-ghost btn-xs" data-pb-swap="${spIdx}" title="Swap left &amp; right photos in this spread">&#8644; Swap</button>`
            : "";

        const photosHtml = photos
          .map((ph, pIdx) => {
            const path = String(ph?.path || "");
            const name = ph?.filename || getBasename(path);
            const tileUrl = `/api/survey/tile?path=${encodeURIComponent(path)}&size=360`;
            const colors = Array.isArray(ph?.palette?.colors) ? ph.palette.colors.slice(0, 5) : [];
            const swatchesHtml = colors.length
              ? `<div class="photobook-swatch-bar" title="Dominant 5-color palette">${colors
                  .map((c) => `<span class="photobook-swatch-seg" style="background:${safeHexColor(c)}"></span>`)
                  .join("")}</div>`
              : "";

            const pr = ph?.print || {};
            const badges = [];
            const maxPrintSize = pr.max_print_size || pr.max_size;
            if (maxPrintSize) {
              const dpiTip = pr.dpi_300_cm ? `300 DPI print size: ${pr.dpi_300_cm}` : "Maximum recommended 300 DPI print size";
              badges.push(
                `<span class="photobook-badge photobook-badge-ok" title="${escHtml(dpiTip)}">${escHtml(maxPrintSize)} @ 300 DPI</span>`
              );
            }
            if (pr.crop_warning) {
              badges.push(
                `<span class="photobook-badge photobook-badge-warn" title="${escHtml(pr.crop_reason || "Aspect ratio may crop near edges")}">Crop Warning</span>`
              );
            }
            if (pr.highlight_warning) {
              badges.push(
                `<span class="photobook-badge photobook-badge-warn" title="Clipped highlights detected — check before printing">Highlight Check</span>`
              );
            }
            if (pr.shadow_warning) {
              badges.push(
                `<span class="photobook-badge photobook-badge-warn" title="Crushed shadows detected — check paper black point">Shadow Check</span>`
              );
            }

            return `
              <div class="photobook-photo-tile" data-pb-photo-path="${escHtml(path)}">
                <div class="photobook-photo-media">
                  <img class="photobook-photo-img" src="${escHtml(tileUrl)}" loading="lazy" alt="${escHtml(name)}" />
                  <span class="photobook-photo-fallback hidden">NO PREVIEW</span>
                  <button type="button" class="photobook-photo-remove" data-pb-remove-sp="${spIdx}" data-pb-remove-ph="${pIdx}" title="Remove photo from photobook" aria-label="Remove ${escHtml(name)}">&times;</button>
                </div>
                ${swatchesHtml}
                <div class="photobook-photo-foot">
                  <span class="photobook-photo-name" title="${escHtml(path)}">${escHtml(name)}</span>
                  <div class="photobook-print-badges">${badges.join("")}</div>
                </div>
              </div>
            `;
          })
          .join("");

        return `
          <article class="photobook-spread-card" draggable="true" data-pb-spread-idx="${spIdx}">
            <div class="photobook-spread-head">
              <div class="photobook-spread-meta">
                <span class="photobook-drag-handle" title="Drag to reorder spreads">&#8942;&#8942;</span>
                <strong>Spread #${spIdx + 1}</strong>
                <span class="pill pill-meta">${escHtml(layoutLbl)}</span>
                ${harmonyHtml}
                <span class="pill pill-meta">${escHtml(tempLbl)}</span>
              </div>
              <div class="photobook-spread-actions">
                ${swapBtnHtml}
                <button type="button" class="btn btn-ghost btn-xs" data-pb-move-up="${spIdx}" ${spIdx === 0 ? "disabled" : ""} title="Move spread up">&uarr;</button>
                <button type="button" class="btn btn-ghost btn-xs" data-pb-move-down="${spIdx}" ${spIdx === spreads.length - 1 ? "disabled" : ""} title="Move spread down">&darr;</button>
              </div>
            </div>
            <div class="photobook-spread-photos ${photos.length === 1 ? "is-single" : ""}">
              ${photosHtml}
            </div>
          </article>
        `;
      })
      .join("");

    bodyEl.innerHTML = `<div class="photobook-spreads-list">${spreadsHtml}</div>`;
    _bindRenderedEvents();
  }

  function _bindRenderedEvents() {
    if (!bodyEl) return;

    bodyEl.querySelectorAll(".photobook-photo-img").forEach((imgEl) => {
      imgEl.addEventListener("error", () => {
        imgEl.style.display = "none";
        const fb = imgEl.nextElementSibling;
        if (fb) fb.classList.remove("hidden");
      });
    });

    bodyEl.querySelectorAll("[data-pb-move-up]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pbMoveUp);
        if (idx > 0 && idx < spreads.length) {
          const [moved] = spreads.splice(idx, 1);
          spreads.splice(idx - 1, 0, moved);
          _render();
        }
      });
    });

    bodyEl.querySelectorAll("[data-pb-move-down]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pbMoveDown);
        if (idx >= 0 && idx < spreads.length - 1) {
          const [moved] = spreads.splice(idx, 1);
          spreads.splice(idx + 1, 0, moved);
          _render();
        }
      });
    });

    bodyEl.querySelectorAll("[data-pb-swap]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.pbSwap);
        const sp = spreads[idx];
        if (sp && Array.isArray(sp.photos) && sp.photos.length === 2) {
          sp.photos = [sp.photos[1], sp.photos[0]];
          _render();
        }
      });
    });

    bodyEl.querySelectorAll("[data-pb-remove-sp]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const spIdx = Number(btn.dataset.pbRemoveSp);
        const phIdx = Number(btn.dataset.pbRemovePh);
        const sp = spreads[spIdx];
        if (!sp || !Array.isArray(sp.photos)) return;
        sp.photos.splice(phIdx, 1);
        if (sp.photos.length === 0) {
          spreads.splice(spIdx, 1);
        } else if (sp.photos.length === 1 && sp.layout === "pair") {
          sp.layout = "hero";
        }
        _render();
      });
    });

    // HTML5 Drag & Drop reordering of spread cards
    bodyEl.querySelectorAll(".photobook-spread-card").forEach((cardEl) => {
      const idx = Number(cardEl.dataset.pbSpreadIdx);
      cardEl.addEventListener("dragstart", (e) => {
        dragSrcIndex = idx;
        cardEl.classList.add("is-dragging");
        if (e.dataTransfer) {
          e.dataTransfer.effectAllowed = "move";
          e.dataTransfer.setData("text/plain", String(idx));
        }
      });
      cardEl.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (dragSrcIndex !== null && dragSrcIndex !== idx) {
          cardEl.classList.add("is-dragover");
        }
      });
      cardEl.addEventListener("dragleave", () => {
        cardEl.classList.remove("is-dragover");
      });
      cardEl.addEventListener("drop", (e) => {
        e.preventDefault();
        cardEl.classList.remove("is-dragover");
        if (dragSrcIndex !== null && dragSrcIndex !== idx && dragSrcIndex >= 0 && dragSrcIndex < spreads.length) {
          const [moved] = spreads.splice(dragSrcIndex, 1);
          spreads.splice(idx, 0, moved);
          dragSrcIndex = null;
          _render();
        }
      });
      cardEl.addEventListener("dragend", () => {
        dragSrcIndex = null;
        cardEl.classList.remove("is-dragging");
        bodyEl.querySelectorAll(".photobook-spread-card.is-dragover").forEach((el) => el.classList.remove("is-dragover"));
      });
    });
  }

  async function _runSequence({ paths = [], collectionId = null } = {}) {
    loading = true;
    _render();
    try {
      const res = await apiFetch("/api/photobook/sequence", {
        method: "POST",
        body: {
          paths: Array.isArray(paths) ? paths : [],
          collection_id: collectionId !== null && collectionId !== undefined && collectionId !== "" ? Number(collectionId) : null,
        },
      });
      spreads = Array.isArray(res?.spreads) ? res.spreads : [];
    } catch (err) {
      spreads = [];
      showToast(`Photobook sequencing failed: ${err.message}`, "error");
    } finally {
      loading = false;
      _render();
    }
  }

  async function exportNumberedSequence() {
    if (loading || exporting) return;
    const orderedPaths = _collectOrderedPaths();
    if (!orderedPaths.length) {
      showToast("No photos in sequence to export.", "info");
      return;
    }
    try {
      const dlg = await apiFetch("/api/dialog/folder", { method: "POST" });
      const targetDir = String(dlg?.path || "").trim();
      if (!targetDir) return;

      exporting = true;
      _updateFooterControls();
      const res = await apiFetch("/api/actions/copy-to-folder", {
        method: "POST",
        body: {
          paths: orderedPaths,
          target_dir: targetDir,
          organize_by_date: false,
          numbered_prefix: true,
        },
      });
      onUndoRedoUpdate?.(res);
      const copied = Number(res?.copied ?? res?.processed ?? orderedPaths.length);
      showToast(
        `Exported ${copied} numbered photo(s) (001_…) to "${getBasename(targetDir)}" (originals untouched).`,
        "success"
      );
    } catch (err) {
      showToast(`Photobook export failed: ${err.message}`, "error");
    } finally {
      exporting = false;
      _updateFooterControls();
    }
  }

  function open({ paths = [], collectionId = null } = {}) {
    if (!modalEl) return;
    if ((!Array.isArray(paths) || paths.length === 0) && (collectionId === null || collectionId === undefined)) {
      showToast("Select photos in Library or choose an Album first.", "info");
      return;
    }
    spreads = [];
    modalEl.classList.remove("hidden");
    _runSequence({ paths, collectionId });
  }

  function close() {
    modalEl?.classList.add("hidden");
  }

  btnCloseXEl?.addEventListener("click", close);
  btnCloseEl?.addEventListener("click", close);
  modalEl?.addEventListener("click", (e) => {
    if (e.target === modalEl) close();
  });
  btnResequenceEl?.addEventListener("click", () => {
    const currentPaths = _collectOrderedPaths();
    if (currentPaths.length >= 2) {
      _runSequence({ paths: currentPaths, collectionId: null });
    }
  });
  btnExportEl?.addEventListener("click", exportNumberedSequence);

  return { open, close };
}
