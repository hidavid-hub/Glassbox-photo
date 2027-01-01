/**
 * DupFinder Pro — Command Palette (Ctrl+K) Controller (Zero-Build ES Module)
 *
 * Owns fuzzy/multi-term filtering, relevance scoring, DOM rendering, focus
 * management, keyboard navigation, and click/backdrop listeners for the
 * Command Palette modal. The command registry itself is supplied via
 * `getCommands()` by `app.js`.
 */
import { escapeHtml as defaultEscapeHtml } from "./utils.js";

/**
 * Compute a deterministic relevance score for a command matching `query`.
 * Higher scores rank earlier; equal scores preserve original registry order.
 */
function scoreCommand(item, query, terms) {
  const title = String(item.title || "").toLowerCase();
  const category = String(item.category || "").toLowerCase();
  const keywords = String(item.keywords || "").toLowerCase();
  let score = 0;

  if (title === query) score += 100;
  else if (title.startsWith(query)) score += 60;
  else if (title.includes(query)) score += 35;

  if (category === query) score += 40;
  else if (category.startsWith(query)) score += 25;
  else if (category.includes(query)) score += 15;

  for (const term of terms) {
    if (title.includes(term)) score += 10;
    else if (category.includes(term)) score += 5;
    else if (keywords.includes(term)) score += 2;
  }

  return score;
}

export function createCommandPaletteController({
  el,
  getCommands,
  closeOtherOverlays = null,
  escapeHtml = defaultEscapeHtml,
}) {
  const paletteState = {
    open: false,
    items: [],
    activeIndex: 0,
  };

  let eventsBound = false;

  function filterCommands(query) {
    const raw = typeof getCommands === "function" ? getCommands() : [];
    const all = Array.isArray(raw) ? raw : [];
    const q = String(query || "").trim().toLowerCase();
    if (!q) return all;

    const terms = q.split(/\s+/).filter(Boolean);
    const matched = [];
    for (let idx = 0; idx < all.length; idx++) {
      const item = all[idx];
      const hay = `${item.category || ""} ${item.title || ""} ${item.keywords || ""}`.toLowerCase();
      if (terms.every((t) => hay.includes(t))) {
        matched.push({ item, idx, score: scoreCommand(item, q, terms) });
      }
    }

    matched.sort((a, b) => (b.score - a.score) || (a.idx - b.idx));
    return matched.map((entry) => entry.item);
  }

  function isOpen() {
    return paletteState.open;
  }

  function renderCommandPalette() {
    if (!el?.cmdPaletteList) return;
    const query = el.cmdPaletteInput?.value || "";
    paletteState.items = filterCommands(query);

    if (paletteState.activeIndex >= paletteState.items.length || paletteState.activeIndex < 0) {
      paletteState.activeIndex = 0;
    }

    if (!paletteState.items.length) {
      el.cmdPaletteList.innerHTML = `<div class="cmd-palette-empty">No matching commands found.</div>`;
      return;
    }

    el.cmdPaletteList.innerHTML = paletteState.items
      .map((item, idx) => {
        const isActive = idx === paletteState.activeIndex;
        const activeCls = isActive ? "active" : "";
        const disabledCls = item.disabled ? "is-disabled" : "";
        const badgeHtml = item.badge
          ? `<span class="cmd-item-badge ${item.badgeActive ? "is-active" : ""}">${escapeHtml(item.badge)}</span>`
          : "";
        return `
          <button type="button" class="cmd-item ${activeCls} ${disabledCls}" data-cmd-idx="${idx}" role="option" aria-selected="${isActive}" ${item.disabled ? "disabled" : ""}>
            <span class="cmd-item-main">
              <span class="cmd-item-cat">${escapeHtml(item.category || "")}</span>
              <span class="cmd-item-title">${escapeHtml(item.title || "")}</span>
            </span>
            ${badgeHtml}
          </button>
        `;
      })
      .join("");

    const activeEl = el.cmdPaletteList.querySelector(".cmd-item.active");
    activeEl?.scrollIntoView({ block: "nearest" });
  }

  function openCommandPalette(initialQuery = "") {
    if (!el?.cmdPaletteModal || !el?.cmdPaletteInput) return;
    if (typeof closeOtherOverlays === "function") {
      closeOtherOverlays();
    }
    paletteState.open = true;
    paletteState.activeIndex = 0;
    el.cmdPaletteInput.value = String(initialQuery ?? "");
    el.cmdPaletteModal.classList.remove("hidden");
    renderCommandPalette();
    el.cmdPaletteInput.focus();
  }

  function closeCommandPalette() {
    if (!el?.cmdPaletteModal) return;
    paletteState.open = false;
    el.cmdPaletteModal.classList.add("hidden");
  }

  function toggleCommandPalette() {
    if (paletteState.open) closeCommandPalette();
    else openCommandPalette();
  }

  function moveSelection(delta) {
    const n = paletteState.items.length;
    if (!n) return;
    paletteState.activeIndex = (paletteState.activeIndex + delta + n) % n;
    renderCommandPalette();
  }

  function executeItem(index) {
    const item = paletteState.items[index];
    if (!item || item.disabled) return;
    closeCommandPalette();
    item.run?.();
  }

  function executeActive() {
    executeItem(paletteState.activeIndex);
  }

  function handleKeydown(e) {
    if ((e.ctrlKey || e.metaKey) && String(e.key || "").toLowerCase() === "k") {
      e.preventDefault();
      toggleCommandPalette();
      return true;
    }

    if (!paletteState.open) return false;

    if (e.key === "Escape") {
      e.preventDefault();
      closeCommandPalette();
      return true;
    }
    if (e.key === "ArrowDown") {
      e.preventDefault();
      moveSelection(1);
      return true;
    }
    if (e.key === "ArrowUp") {
      e.preventDefault();
      moveSelection(-1);
      return true;
    }
    if (e.key === "Enter") {
      e.preventDefault();
      executeActive();
      return true;
    }
    return true;
  }

  function bindEvents() {
    if (eventsBound) return;
    eventsBound = true;

    el?.btnCmdPalette?.addEventListener("click", (e) => {
      e.stopPropagation();
      openCommandPalette();
    });

    el?.cmdPaletteInput?.addEventListener("input", () => {
      paletteState.activeIndex = 0;
      renderCommandPalette();
    });

    el?.cmdPaletteList?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-cmd-idx]");
      if (!btn) return;
      executeItem(Number(btn.dataset.cmdIdx));
    });

    el?.cmdPaletteModal?.addEventListener("click", (e) => {
      if (e.target === el.cmdPaletteModal || e.target?.closest?.("#btn-cmd-palette-close")) {
        closeCommandPalette();
      }
    });
  }

  return {
    isOpen,
    openCommandPalette,
    closeCommandPalette,
    toggleCommandPalette,
    renderCommandPalette,
    moveSelection,
    executeActive,
    handleKeydown,
    bindEvents,
  };
}
