/**
 * People Manager Modal Controller (v8.10.0 Phase D)
 * 100% local offline face identity clustering, inline rename, Priority-Person toggle,
 * cluster merge, Filter-by-Person, and one-click privacy wipe.
 */

import { escapeHtml } from "./compare.js";

export function createPeopleManager(deps) {
  const {
    modalEl,
    bodyEl,
    filterBarEl,
    searchInputEl,
    clearSearchBtnEl,
    unnamedOnlyEl,
    statusPillEl,
    btnClusterEl,
    btnReverseFaceEl,
    btnRebuildProtosEl,
    btnRematchUnnamedEl,
    btnClearEl,
    btnCloseXEl,
    btnCloseEl,
    apiFetch,
    showToast,
    onFilterByPerson,
    onYearlyEvolution,
    onPeopleChanged,
    onOpenModelManager,
    onOpenReverseFace,
  } = deps;

  let peopleList = [];
  let isReady = false;
  let isEnabled = false;
  let busy = false;
  let rebuildingProtos = false;
  let rematchingUnnamed = false;
  let clearConfirmPending = false;
  let clearConfirmTimer = null;
  let mergeSourceId = null;
  let highlightedIds = new Set();
  let searchQuery = "";
  let unnamedOnly = false;
  let zoomPopoverEl = null;

  function _ensureZoomPopover() {
    if (zoomPopoverEl) return zoomPopoverEl;
    const pop = document.createElement("div");
    pop.className = "person-avatar-zoom-popover hidden";
    pop.setAttribute("aria-hidden", "true");
    document.body.appendChild(pop);
    zoomPopoverEl = pop;
    return pop;
  }

  function _hideAvatarZoom() {
    if (zoomPopoverEl) {
      zoomPopoverEl.classList.add("hidden");
    }
  }

  function _showAvatarZoom(anchorEl, person) {
    if (!anchorEl || !person || !person.avatar_url) return;
    const pop = _ensureZoomPopover();
    const zoomUrl = `${person.avatar_url}?size=224&v=${encodeURIComponent(person.face_count)}`;
    const sub = `${person.file_count} ${person.file_count === 1 ? "photo" : "photos"} · ${person.face_count} ${person.face_count === 1 ? "face" : "faces"}`;
    pop.innerHTML = `
      <img class="person-avatar-zoom-img" src="${escapeHtml(zoomUrl)}" alt="${escapeHtml(person.name)}" />
      <div class="person-avatar-zoom-caption">
        <div class="person-avatar-zoom-name">${escapeHtml(person.name)}</div>
        <div class="person-avatar-zoom-sub">${escapeHtml(sub)}</div>
      </div>
    `;
    pop.classList.remove("hidden");
    const rect = anchorEl.getBoundingClientRect();
    const popW = pop.offsetWidth || 220;
    const popH = pop.offsetHeight || 264;
    const gap = 12;
    let left = rect.right + gap;
    if (left + popW > window.innerWidth - 10) {
      left = rect.left - popW - gap;
    }
    left = Math.max(10, Math.min(left, window.innerWidth - popW - 10));
    let top = rect.top + rect.height * 0.5 - popH * 0.5;
    top = Math.max(10, Math.min(top, window.innerHeight - popH - 10));
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function _resetClearConfirm() {
    clearConfirmPending = false;
    if (clearConfirmTimer) {
      clearTimeout(clearConfirmTimer);
      clearConfirmTimer = null;
    }
    if (btnClearEl) {
      btnClearEl.textContent = "Clear All People Data";
      btnClearEl.classList.remove("btn-danger");
      btnClearEl.classList.add("btn-danger-soft");
    }
  }

  function _initials(name) {
    const parts = String(name || "?").trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return "?";
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[1][0]).toUpperCase();
  }

  function render() {
    _hideAvatarZoom();
    if (!bodyEl) return;
    if (statusPillEl) {
      if (!isReady) {
        statusPillEl.textContent = "SFace / YuNet not installed";
        statusPillEl.className = "selection-pill is-warn";
      } else if (!isEnabled) {
        statusPillEl.textContent = "Opt-in disabled (Settings → AI)";
        statusPillEl.className = "selection-pill";
      } else {
        statusPillEl.textContent = `${peopleList.length} ${peopleList.length === 1 ? "person" : "people"}`;
        statusPillEl.className = "selection-pill has-selection";
      }
    }
    if (btnClusterEl) {
      btnClusterEl.disabled = busy || rebuildingProtos || rematchingUnnamed || !isReady || !isEnabled;
      btnClusterEl.textContent = busy ? "Clustering…" : "Cluster Active Scan";
    }
    if (btnRebuildProtosEl) {
      const hasNamed = peopleList.some((p) => p?.is_named);
      btnRebuildProtosEl.disabled =
        busy || rebuildingProtos || rematchingUnnamed || !isReady || !isEnabled || !hasNamed;
      btnRebuildProtosEl.textContent = rebuildingProtos ? "Rebuilding…" : "Rebuild Face Models";
    }
    if (btnRematchUnnamedEl) {
      const hasNamed = peopleList.some((p) => p?.is_named);
      const hasUnnamed = peopleList.some((p) => p && !p.is_named);
      btnRematchUnnamedEl.disabled =
        busy || rebuildingProtos || rematchingUnnamed || !isReady || !isEnabled || !hasNamed || !hasUnnamed;
      btnRematchUnnamedEl.textContent = rematchingUnnamed ? "Re-Matching…" : "Re-Match Unnamed";
    }
    if (btnClearEl) {
      btnClearEl.disabled = busy || rebuildingProtos || rematchingUnnamed || peopleList.length === 0;
    }
    if (filterBarEl) {
      filterBarEl.classList.toggle("hidden", !isReady || !isEnabled || peopleList.length === 0);
    }
    if (clearSearchBtnEl) {
      clearSearchBtnEl.classList.toggle("hidden", !searchQuery.trim());
    }

    if (!isReady) {
      bodyEl.innerHTML = `
        <div class="people-empty-state">
          <p><strong>SFace Face Identity</strong> requires the optional offline ONNX models (<strong>YuNet</strong> + <strong>SFace</strong>, ~43 MB total, 100% local CPU).</p>
          <button type="button" class="btn btn-primary btn-sm" id="btn-people-install-sface">Open Model Manager&hellip;</button>
        </div>
      `;
      bodyEl.querySelector("#btn-people-install-sface")?.addEventListener("click", () => {
        close();
        onOpenModelManager?.();
      });
      return;
    }

    if (!isEnabled) {
      bodyEl.innerHTML = `
        <div class="people-empty-state">
          <p>Face Identity Clustering is strictly <strong>opt-in</strong>. Enable <strong>Face Identity Clustering</strong> in <em>Settings → AI</em> to cluster faces and prioritize key people.</p>
        </div>
      `;
      return;
    }

    if (!peopleList.length) {
      bodyEl.innerHTML = `
        <div class="people-empty-state">
          <p>No people clustered yet. Run a scan and click <strong>Cluster Active Scan</strong> to group faces locally.</p>
        </div>
      `;
      return;
    }

    const mergeBannerHtml = mergeSourceId
      ? (() => {
          const src = peopleList.find((p) => p.person_id === mergeSourceId);
          return src
            ? `
              <div class="people-merge-banner">
                <span>Merging <strong>${escapeHtml(src.name)}</strong> — click <strong>Merge Here</strong> on the target person.</span>
                <button type="button" class="btn btn-ghost btn-xs" id="btn-people-cancel-merge">Cancel</button>
              </div>
            `
            : "";
        })()
      : "";

    const qNorm = searchQuery.trim().toLowerCase();
    const visiblePeople = peopleList.filter((p) => {
      if (unnamedOnly && p.is_named) return false;
      if (qNorm && !String(p.name || "").toLowerCase().includes(qNorm)) return false;
      return true;
    });

    if (!visiblePeople.length) {
      bodyEl.innerHTML = `
        <div class="people-empty-state">
          <p>No people match the current filter.</p>
          <button type="button" class="btn btn-secondary btn-xs" id="btn-people-reset-filter">Clear Filter</button>
        </div>
      `;
      bodyEl.querySelector("#btn-people-reset-filter")?.addEventListener("click", () => {
        searchQuery = "";
        unnamedOnly = false;
        if (searchInputEl) searchInputEl.value = "";
        if (unnamedOnlyEl) unnamedOnlyEl.checked = false;
        render();
      });
      return;
    }

    const cardsHtml = visiblePeople
      .map((p) => {
        const isMergeSrc = mergeSourceId === p.person_id;
        const isHighlighted = highlightedIds.has(String(p.person_id));
        const avatarHtml = p.avatar_url
          ? `<img class="person-avatar-img" src="${escapeHtml(p.avatar_url)}?v=${encodeURIComponent(p.face_count)}" alt="${escapeHtml(p.name)}" data-img-fallback="next" /><span class="person-avatar-fallback hidden">${escapeHtml(_initials(p.name))}</span>`
          : `<span class="person-avatar-fallback">${escapeHtml(_initials(p.name))}</span>`;

        const mergeActionHtml = mergeSourceId
          ? isMergeSrc
            ? `<span class="pill pill-meta">Source</span>`
            : `<button type="button" class="btn btn-primary btn-xs" data-merge-target="${escapeHtml(p.person_id)}">Merge Here</button>`
          : `<button type="button" class="btn btn-ghost btn-xs" data-merge-start="${escapeHtml(p.person_id)}" title="Merge this person into another cluster" ${peopleList.length < 2 ? "disabled" : ""}>Merge&hellip;</button>`;

        const protoCount = Number(p.prototype_count || 0);
        const protoBadgeHtml =
          protoCount >= 1
            ? `<span class="person-proto-pill" title="Multi-Prototype Face Model: ${protoCount} sub-centroid${protoCount === 1 ? "" : "s"} covering angles, lighting &amp; age">${protoCount} ${protoCount === 1 ? "profile" : "profiles"}</span>`
            : "";

        return `
          <div class="person-card ${p.is_priority ? "is-priority" : ""} ${isMergeSrc ? "is-merge-source" : ""} ${isHighlighted ? "is-highlighted" : ""}" data-person-id="${escapeHtml(p.person_id)}">
            <div class="person-card-top">
              <div class="person-avatar ${p.avatar_url ? "has-zoom" : ""}" data-avatar-person-id="${escapeHtml(p.person_id)}" ${p.avatar_url ? 'title="Hover to enlarge face preview"' : ""}>${avatarHtml}</div>
              <div class="person-card-info">
                <div class="person-rename-row">
                  <input type="text" class="input-text input-compact person-name-input" data-rename-input="${escapeHtml(p.person_id)}" value="${escapeHtml(p.name)}" maxlength="80" aria-label="Person name" />
                  <button type="button" class="btn btn-secondary btn-xs" data-rename-save="${escapeHtml(p.person_id)}" title="Save name (enables dupfinder|person|Name Auto-Tag)">Save</button>
                </div>
                <div class="person-meta-line">
                  <span>${p.file_count} ${p.file_count === 1 ? "photo" : "photos"} &middot; ${p.face_count} ${p.face_count === 1 ? "face" : "faces"}</span>
                  ${p.is_named ? `<span class="pill pill-meta" title="Named person — eligible for dupfinder|person|${escapeHtml(p.name)}">Named</span>` : ""}
                  ${protoBadgeHtml}
                </div>
              </div>
            </div>
            <div class="person-card-actions">
              <button type="button" class="btn ${p.is_priority ? "btn-primary" : "btn-secondary"} btn-xs" data-toggle-priority="${escapeHtml(p.person_id)}" aria-pressed="${p.is_priority ? "true" : "false"}" title="Prioritize this person's open eyes &amp; eye sharpness in bursts and Highlights">
                ${p.is_priority ? "&#9733; Priority" : "&#9734; Priority"}
              </button>
              <button type="button" class="btn btn-secondary btn-xs" data-filter-person="${escapeHtml(p.person_id)}" title="Filter scan results to photos containing this person">Filter</button>
              <button type="button" class="btn btn-secondary btn-xs" data-evolution-person="${escapeHtml(p.person_id)}" title="Yearly Evolution: best portrait per year in Library Mode">Yearly Evolution</button>
              ${mergeActionHtml}
            </div>
          </div>
        `;
      })
      .join("");

    bodyEl.innerHTML = `${mergeBannerHtml}<div class="people-grid">${cardsHtml}</div>`;

    bodyEl.querySelector("#btn-people-cancel-merge")?.addEventListener("click", () => {
      mergeSourceId = null;
      render();
    });

    bodyEl.querySelectorAll("[data-rename-save]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.renameSave;
        const inp = bodyEl.querySelector(`[data-rename-input="${CSS.escape(pid)}"]`);
        if (inp) renamePerson(pid, inp.value);
      });
    });

    bodyEl.querySelectorAll("[data-rename-input]").forEach((inp) => {
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          renamePerson(inp.dataset.renameInput, inp.value);
        }
      });
    });

    bodyEl.querySelectorAll("[data-toggle-priority]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.togglePriority;
        const person = peopleList.find((p) => p.person_id === pid);
        if (person) togglePriority(pid, !person.is_priority);
      });
    });

    bodyEl.querySelectorAll("[data-filter-person]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.filterPerson;
        const person = peopleList.find((p) => p.person_id === pid);
        if (person) {
          close();
          onFilterByPerson?.(person);
        }
      });
    });

    bodyEl.querySelectorAll("[data-evolution-person]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.evolutionPerson;
        const person = peopleList.find((p) => p.person_id === pid);
        if (person) {
          close();
          onYearlyEvolution?.(person);
        }
      });
    });

    bodyEl.querySelectorAll("[data-merge-start]").forEach((btn) => {
      btn.addEventListener("click", () => {
        mergeSourceId = btn.dataset.mergeStart;
        render();
      });
    });

    bodyEl.querySelectorAll("[data-merge-target]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const targetId = btn.dataset.mergeTarget;
        if (mergeSourceId && targetId && mergeSourceId !== targetId) {
          mergePeople(mergeSourceId, targetId);
        }
      });
    });

    bodyEl.querySelectorAll(".person-avatar.has-zoom[data-avatar-person-id]").forEach((avatarEl) => {
      avatarEl.addEventListener("mouseenter", () => {
        const pid = avatarEl.dataset.avatarPersonId;
        const person = peopleList.find((p) => p.person_id === pid);
        if (person) _showAvatarZoom(avatarEl, person);
      });
      avatarEl.addEventListener("mouseleave", _hideAvatarZoom);
    });
  }

  async function refresh() {
    try {
      const data = await apiFetch("/api/people");
      isReady = Boolean(data?.ready);
      isEnabled = Boolean(data?.enabled);
      peopleList = Array.isArray(data?.people) ? data.people : [];
      if (mergeSourceId && !peopleList.some((p) => p.person_id === mergeSourceId)) {
        mergeSourceId = null;
      }
      render();
    } catch (err) {
      showToast(`Failed to load people: ${err.message}`, "error");
    }
  }

  async function runCluster() {
    if (busy) return;
    busy = true;
    render();
    try {
      const res = await apiFetch("/api/people/cluster", { method: "POST", body: {} });
      peopleList = Array.isArray(res?.people) ? res.people : [];
      const scanned = Number(res?.scanned_files ?? 0);
      const assigned = Number(res?.assigned_faces ?? 0);
      const count = Number(res?.people_count ?? 0);
      if (scanned === 0) {
        showToast("No photos to cluster — add a Scan Folder or run a scan first.", "info");
      } else if (assigned === 0) {
        showToast(`Scanned ${scanned} photo(s), but no clear faces were detected.`, "info");
      } else {
        showToast(
          `Scanned ${scanned} photo(s): clustered ${assigned} face(s) into ${count} person cluster(s).`,
          "success"
        );
      }
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Face clustering failed: ${err.message}`, "error");
    } finally {
      busy = false;
      render();
    }
  }

  async function rebuildPrototypes() {
    if (busy || rebuildingProtos) return;
    rebuildingProtos = true;
    render();
    try {
      const res = await apiFetch("/api/people/rebuild-prototypes", {
        method: "POST",
        body: { person_id: null, max_prototypes: 5 },
      });
      const updated = Number(res?.persons_updated ?? 0);
      const totalProtos = Number(res?.total_prototypes ?? 0);
      await refresh();
      showToast(
        `Rebuilt ${totalProtos} sub-centroid${totalProtos === 1 ? "" : "s"} across ${updated} named ${updated === 1 ? "person" : "people"}.`,
        "success"
      );
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Rebuild face models failed: ${err.message}`, "error");
    } finally {
      rebuildingProtos = false;
      render();
    }
  }

  async function rematchUnnamed() {
    if (busy || rebuildingProtos || rematchingUnnamed) return;
    rematchingUnnamed = true;
    render();
    try {
      const res = await apiFetch("/api/people/rematch-unnamed", {
        method: "POST",
        body: {},
      });
      if (Array.isArray(res?.people)) {
        peopleList = res.people;
      } else {
        await refresh();
      }
      if (mergeSourceId && !peopleList.some((p) => p.person_id === mergeSourceId)) {
        mergeSourceId = null;
      }
      render();
      const matchedFaces = Number(res?.matched_faces ?? 0);
      const affectedPhotos = Number(res?.affected_photos ?? 0);
      if (matchedFaces > 0) {
        showToast(
          `Matched ${matchedFaces} unnamed ${matchedFaces === 1 ? "face" : "faces"} across ${affectedPhotos} ${affectedPhotos === 1 ? "photo" : "photos"}`,
          "success"
        );
      } else {
        showToast("No additional unnamed faces matched above the current threshold", "info");
      }
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Re-match unnamed faces failed: ${err.message}`, "error");
    } finally {
      rematchingUnnamed = false;
      render();
    }
  }

  async function renamePerson(personId, rawName) {
    const clean = String(rawName || "").trim();
    if (!clean) {
      showToast("Person name cannot be empty.", "warning");
      return;
    }
    try {
      await apiFetch(`/api/people/${encodeURIComponent(personId)}`, {
        method: "PATCH",
        body: { name: clean },
      });
      showToast(`Renamed person to "${clean}".`, "success");
      await refresh();
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Rename failed: ${err.message}`, "error");
    }
  }

  async function togglePriority(personId, nextPriority) {
    try {
      await apiFetch(`/api/people/${encodeURIComponent(personId)}`, {
        method: "PATCH",
        body: { is_priority: Boolean(nextPriority) },
      });
      await refresh();
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Priority update failed: ${err.message}`, "error");
    }
  }

  async function mergePeople(sourceId, targetId) {
    try {
      const res = await apiFetch("/api/people/merge", {
        method: "POST",
        body: { source_person_id: sourceId, target_person_id: targetId },
      });
      mergeSourceId = null;
      showToast(`Merged into "${res?.person?.name || "target"}".`, "success");
      await refresh();
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Merge failed: ${err.message}`, "error");
    }
  }

  async function clearAllPeople() {
    if (!clearConfirmPending) {
      clearConfirmPending = true;
      if (btnClearEl) {
        btnClearEl.textContent = "Click Again to Confirm Wipe";
        btnClearEl.classList.remove("btn-danger-soft");
        btnClearEl.classList.add("btn-danger");
      }
      clearConfirmTimer = setTimeout(_resetClearConfirm, 4500);
      return;
    }
    _resetClearConfirm();
    try {
      const res = await apiFetch("/api/people", { method: "DELETE" });
      peopleList = [];
      mergeSourceId = null;
      highlightedIds.clear();
      render();
      showToast(
        `Cleared ${res?.deleted_people ?? 0} person profile(s) and all stored face embeddings.`,
        "success"
      );
      await onPeopleChanged?.(peopleList);
    } catch (err) {
      showToast(`Clear people data failed: ${err.message}`, "error");
    }
  }

  function open({ highlightIds = [] } = {}) {
    if (!modalEl) return;
    mergeSourceId = null;
    searchQuery = "";
    unnamedOnly = false;
    if (searchInputEl) searchInputEl.value = "";
    if (unnamedOnlyEl) unnamedOnlyEl.checked = false;
    highlightedIds = new Set(
      Array.isArray(highlightIds) ? highlightIds.map((id) => String(id || "").trim()).filter(Boolean) : []
    );
    _resetClearConfirm();
    modalEl.classList.remove("hidden");
    refresh().then(() => {
      if (highlightedIds.size > 0 && bodyEl) {
        const firstHighlighted = bodyEl.querySelector(".person-card.is-highlighted");
        if (firstHighlighted) {
          firstHighlighted.scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
        const firstUnnamed = peopleList.find(
          (p) => highlightedIds.has(String(p.person_id)) && !p.is_named
        );
        if (firstUnnamed) {
          const inp = bodyEl.querySelector(
            `[data-rename-input="${CSS.escape(String(firstUnnamed.person_id))}"]`
          );
          if (inp) {
            inp.focus();
            inp.select();
          }
        }
      }
    });
  }

  function close() {
    if (!modalEl) return;
    _hideAvatarZoom();
    _resetClearConfirm();
    mergeSourceId = null;
    highlightedIds.clear();
    modalEl.classList.add("hidden");
  }

  bodyEl?.addEventListener("scroll", _hideAvatarZoom, { passive: true });

  searchInputEl?.addEventListener("input", () => {
    searchQuery = searchInputEl.value;
    render();
  });
  clearSearchBtnEl?.addEventListener("click", () => {
    searchQuery = "";
    if (searchInputEl) {
      searchInputEl.value = "";
      searchInputEl.focus();
    }
    render();
  });
  unnamedOnlyEl?.addEventListener("change", () => {
    unnamedOnly = Boolean(unnamedOnlyEl.checked);
    render();
  });

  btnCloseXEl?.addEventListener("click", close);
  btnCloseEl?.addEventListener("click", close);
  btnClusterEl?.addEventListener("click", runCluster);
  btnReverseFaceEl?.addEventListener("click", () => {
    close();
    onOpenReverseFace?.();
  });
  btnRebuildProtosEl?.addEventListener("click", rebuildPrototypes);
  btnRematchUnnamedEl?.addEventListener("click", rematchUnnamed);
  btnClearEl?.addEventListener("click", clearAllPeople);
  modalEl?.addEventListener("click", (e) => {
    if (e.target === modalEl) close();
  });

  return { open, close, refresh, clearAllPeople };
}
