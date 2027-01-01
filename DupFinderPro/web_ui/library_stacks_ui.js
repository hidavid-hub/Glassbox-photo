/**
 * GlassBox Photo — Library Mode Stacks UI Mixin (extracted from web_ui/library.js in v9.14.28)
 * Zero-Build Vanilla ES Module — Strict CSP compliant.
 */

export function applyLibraryStacksMethods(LibraryViewClass, { escHtml, getBasename }) {
  class _LibraryStacksMixin {
  _getOrderedStackItems(entry) {
    const rawItems = Array.isArray(entry?.items) ? entry.items : [];
    const overridePath = this._stackCoverOverride.get(String(entry?.stack_id || ""));
    if (!overridePath) return rawItems;
    const idx = rawItems.findIndex((it) => String(it?.path || "") === overridePath);
    if (idx <= 0) return rawItems;
    return [rawItems[idx], ...rawItems.slice(0, idx), ...rawItems.slice(idx + 1)];
  }

  _renderStackedGrid() {
    if (!this.el.grid) return;
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    if (!entries.length) {
      const msg = this.stackConfig.only_stacks
        ? `<h3>No Similar Photo Stacks Found</h3><p>Try switching similarity to <strong>Loose</strong>, unchecking <strong>Stacks Only</strong>, or syncing AI vectors first.</p>`
        : `<h3>No Matching Library Photos</h3><p>Try clearing a facet filter or adjusting your search query.</p>`;
      this.el.grid.innerHTML = `<div class="empty-state">${msg}</div>`;
      return;
    }

    const idxByPath = new Map();
    this.items.forEach((it, i) => {
      const p = String(it?.path || "");
      if (p && !idxByPath.has(p)) idxByPath.set(p, i);
    });

    let stackOrdinal = 0;
    const chunks = [];
    for (const entry of entries) {
      if (entry.kind === "stack") {
        stackOrdinal += 1;
        const stackId = String(entry.stack_id || `stk_${stackOrdinal}`);
        const ordered = this._getOrderedStackItems(entry);
        if (!ordered.length) continue;
        const avgPct = Math.round(Number(entry.avg_sim || 0) * 100);
        const isExpanded = this.expandedStackIds.has(stackId);
        const selectedInStack = ordered.filter((it) => this.selectedPaths.has(String(it.path || ""))).length;
        const allSelected = selectedInStack === ordered.length && ordered.length > 0;

        if (!isExpanded) {
          const cover = ordered[0];
          const flatIdx = idxByPath.get(String(cover.path || "")) ?? 0;
          chunks.push(
            this._renderSingleCardHtml(cover, flatIdx, {
              kind: "collapsed",
              stackId,
              count: ordered.length,
              avgSim: Number(entry.avg_sim || 0),
              selectedInStack,
              bracketProtected: Boolean(entry.bracket_protected),
              bracketKind: entry.bracket_kind || null,
              bracketLabel: entry.bracket_label || null,
              bracketReason: entry.bracket_reason || null,
            })
          );
        } else {
          const memberHtml = ordered
            .map((it, mIdx) => {
              const flatIdx = idxByPath.get(String(it.path || "")) ?? 0;
              return this._renderSingleCardHtml(it, flatIdx, {
                kind: "expanded_member",
                stackId,
                isCover: mIdx === 0,
              });
            })
            .join("");
          const isBracketProtected = Boolean(entry.bracket_protected);
          const bracketBadgeHtml = isBracketProtected
            ? `<span class="lib-pill-bracket is-${escHtml(entry.bracket_kind || "hdr")}" title="${escHtml(entry.bracket_reason || "Protected multi-frame set — skipped by Auto-Cull")}">&#128274; ${escHtml(entry.bracket_label || "HDR")}</span>`
            : "";
          const pickBestBtnHtml = isBracketProtected
            ? `<button type="button" class="btn btn-secondary btn-xs" data-stack-pick-best="${escHtml(stackId)}" title="${escHtml(entry.bracket_reason || "Protected HDR / Focus-Stack / Pano set — frames are needed together for merging")}">&#128274; Protected Set</button>
                  <button type="button" class="btn btn-accent-soft btn-xs" data-stack-send-catalog="${escHtml(stackId)}" title="Export this ${escHtml(entry.bracket_label || "HDR")} set as a named group &amp; tag to darktable / Lightroom">&#8599; Send Set to DT/LR</button>`
            : `<button type="button" class="btn btn-accent-soft btn-xs" data-stack-pick-best="${escHtml(stackId)}" title="Mark the cover photo as ★ Winner and all other photos in this stack as Rejected">&#9733; Pick Best (Reject Rest)</button>`;
          chunks.push(`
            <section class="lib-stack-group" data-stack-group="${escHtml(stackId)}">
              <header class="lib-stack-group-head">
                <div class="lib-stack-group-info">
                  <span class="lib-stack-group-badge">&#128218; Stack #${stackOrdinal}</span>
                  ${bracketBadgeHtml}
                  <span class="lib-stack-group-meta">${ordered.length} similar photos &middot; avg ${avgPct}%${selectedInStack > 0 ? ` &middot; ${selectedInStack} selected` : ""}</span>
                </div>
                <div class="lib-stack-group-actions">
                  ${pickBestBtnHtml}
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-survey="${escHtml(stackId)}" title="Open all photos in this stack in Knockout Survey">Survey</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-compare="${escHtml(stackId)}" title="Compare this stack side-by-side in A/B Compare with knockout &amp; auto-next">A/B Compare</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-stack-select-all="${escHtml(stackId)}" title="Select all photos in this stack for batch actions (Stars, Labels, Tags, Album, Trash)">${allSelected ? "Deselect Set" : "Select Set"}</button>
                  <button type="button" class="btn btn-ghost btn-xs" data-stack-toggle="${escHtml(stackId)}" title="Collapse stack back into a single card">&#9650; Collapse</button>
                </div>
              </header>
              <div class="library-grid lib-stack-group-grid">${memberHtml}</div>
            </section>
          `);
        }
      } else if (entry.item) {
        const flatIdx = idxByPath.get(String(entry.item.path || "")) ?? 0;
        chunks.push(this._renderSingleCardHtml(entry.item, flatIdx, null));
      }
    }

    this._ensureGridDelegatedEvents();
    const CHUNK_THRESHOLD = 240;
    const INITIAL_SYNC_CHUNKS = 180;
    if (chunks.length <= CHUNK_THRESHOLD) {
      this.el.grid.innerHTML = `<div class="library-grid">${chunks.join("")}</div>`;
      return;
    }
    const seq = this._renderSeq;
    this.el.grid.innerHTML = `<div class="library-grid">${chunks.slice(0, INITIAL_SYNC_CHUNKS).join("")}</div>`;
    let cursor = INITIAL_SYNC_CHUNKS;
    const scheduleFrame =
      typeof requestAnimationFrame === "function" ? requestAnimationFrame : (cb) => setTimeout(cb, 0);
    const pumpStackChunks = () => {
      if (seq !== this._renderSeq) return;
      this._renderRafId = null;
      const gridContainer = this.el.grid?.querySelector(".library-grid");
      if (!gridContainer || cursor >= chunks.length) return;
      const end = Math.min(cursor + CHUNK_THRESHOLD, chunks.length);
      gridContainer.insertAdjacentHTML("beforeend", chunks.slice(cursor, end).join(""));
      cursor = end;
      if (cursor < chunks.length) {
        this._renderRafId = scheduleFrame(pumpStackChunks);
      }
    };
    this._renderRafId = scheduleFrame(pumpStackChunks);
  }

  _bindStackGroupEvents() {
    this._ensureGridDelegatedEvents();
  }

  _findStackEntry(stackId) {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    return entries.find((e) => e.kind === "stack" && String(e.stack_id) === String(stackId)) || null;
  }

  _syncStackBarUi() {
    if (this.el.btnStackSimilar) {
      this.el.btnStackSimilar.classList.toggle("active", this.stackMode);
      this.el.btnStackSimilar.setAttribute("aria-pressed", this.stackMode ? "true" : "false");
      this.el.btnStackSimilar.textContent = this.stackMode ? "Stack Similar: On" : "Stack Similar";
    }
    if (this.el.stackBar) {
      this.el.stackBar.classList.toggle("hidden", !this.stackMode);
    }
    const isBurst = this.stackConfig.mode === "burst";
    if (this.el.btnStackModeVisual) {
      this.el.btnStackModeVisual.classList.toggle("active", !isBurst);
      this.el.btnStackModeVisual.setAttribute("aria-pressed", !isBurst ? "true" : "false");
    }
    if (this.el.btnStackModeBurst) {
      this.el.btnStackModeBurst.classList.toggle("active", isBurst);
      this.el.btnStackModeBurst.setAttribute("aria-pressed", isBurst ? "true" : "false");
    }
    if (this.el.stackWindowWrap) {
      this.el.stackWindowWrap.classList.toggle("hidden", !isBurst);
    }
    if (this.el.stackSensitivity) {
      this.el.stackSensitivity.value = this.stackConfig.stack_sensitivity || "balanced";
    }
    if (this.el.stackWindow) {
      this.el.stackWindow.value = String(this.stackConfig.time_window_sec || 300);
    }
    if (this.el.chkStackOnly) {
      this.el.chkStackOnly.checked = Boolean(this.stackConfig.only_stacks);
    }
    if (this.el.stackSummary) {
      if (this.stackMode && this.stackData) {
        const sc = Number(this.stackData.stack_count || 0);
        const si = Number(this.stackData.stacked_items || 0);
        const tot = Number(this.stackData.total_items || 0);
        const usedEmb = Number(this.stackData.used_embeddings || 0);
        const ms = Math.round(Number(this.stackData.took_ms || 0));
        if (sc === 0 && tot > 0 && usedEmb === 0) {
          this.el.stackSummary.textContent = "0 stacks · No AI vectors indexed yet — click Sync Library";
        } else {
          this.el.stackSummary.textContent = `${sc} stack${sc === 1 ? "" : "s"} · ${si} similar photos · ${ms} ms`;
        }
      } else {
        this.el.stackSummary.textContent = "";
      }
    }
    const hasCullableStacks = Boolean(
      this.stackMode &&
        Array.isArray(this.stackData?.entries) &&
        this.stackData.entries.some((e) => e.kind === "stack" && Array.isArray(e.items) && e.items.length >= 2)
    );
    if (this.el.btnAutoCullStacks) {
      this.el.btnAutoCullStacks.classList.toggle("hidden", !hasCullableStacks);
    }
    if (this.el.btnUndoAutoCull) {
      this.el.btnUndoAutoCull.classList.toggle("hidden", !this._lastStackCullSnapshot);
    }
    if (this.el.btnResetUnstacked) {
      const showResetUnstacked =
        Boolean(this.stackMode) && this.stackMode !== "off" && this._excludedStackCount > 0;
      this.el.btnResetUnstacked.classList.toggle("hidden", !showResetUnstacked);
      if (showResetUnstacked) {
        this.el.btnResetUnstacked.textContent = `Reset Unstacked (${this._excludedStackCount})`;
      }
    }
  }

  async toggleStackMode(force = null) {
    const next = force === null ? !this.stackMode : Boolean(force);
    this.stackMode = next;
    this._persistSetting({ library_stack_similar: next });
    if (!next) {
      this.stackData = null;
      this.expandedStackIds.clear();
      this._syncStackBarUi();
      await this.queryItems();
      return;
    }
    this.highlightsMode = null;
    this._syncStackBarUi();
    await this.queryStacks();
  }

  async setStackModeKind(kind) {
    const norm = kind === "burst" ? "burst" : "visual";
    if (this.stackConfig.mode === norm && this.stackMode) return;
    this.stackConfig.mode = norm;
    this._persistSetting({ library_stack_mode: norm });
    this._syncStackBarUi();
    if (this.stackMode) {
      await this.queryStacks();
    }
  }

  async queryStacks() {
    this._cancelPendingGridChunks();
    this.timeTravel = null;
    this.highlightsMode = null;
    this.loadingQuery = true;
    const epoch = ++this._queryEpoch;
    const f = this.filters;
    const payload = {
      mode: this.stackConfig.mode || "visual",
      stack_sensitivity: this.stackConfig.stack_sensitivity || "balanced",
      time_window_sec: Number(this.stackConfig.time_window_sec || 300),
      min_stack_size: 2,
      only_stacks: Boolean(this.stackConfig.only_stacks),
      sort: f.sort || "date_desc",
      include_offline: Boolean(f.include_offline),
      semantic: Boolean(f.semantic),
      sensitivity: f.sensitivity || "balanced",
      pair_raw_jpeg: Boolean(this.pairRawJpeg),
    };
    if (f.q.trim()) payload.q = f.q.trim();
    const selRoots = this._getSelectedRootIds();
    if (selRoots.length === 1) payload.root_id = Number(selRoots[0]);
    else if (selRoots.length > 1) payload.root_ids = selRoots;
    if (f.year !== null) payload.year = f.year;
    if (f.month !== null) payload.month = f.month;
    if (f.date_from) payload.date_from = f.date_from;
    if (f.date_to) payload.date_to = f.date_to;
    if (f.camera) payload.camera = f.camera;
    if (f.lens) payload.lens = f.lens;
    if (f.place) payload.place = f.place;
    if (f.person) payload.person = f.person;
    if (f.tag) payload.tag = f.tag;
    if (f.is_blink !== null) payload.is_blink = f.is_blink;
    if (f.any_smile !== null) payload.any_smile = f.any_smile;
    if (f.any_eye_contact !== null) payload.any_eye_contact = f.any_eye_contact;
    if (f.clutter_type) payload.clutter_type = f.clutter_type;
    if (f.exposure_status) payload.exposure_status = f.exposure_status;
    if (f.edited_only !== null) payload.edited_only = f.edited_only;
    if (f.collection_id !== null) payload.collection_id = f.collection_id;
    if (f.min_rating !== null) payload.min_rating = f.min_rating;
    if (f.xmp_label) payload.xmp_label = f.xmp_label;
    if (f.survey_mark) payload.survey_mark = f.survey_mark;
    if (f.catalog_status) payload.catalog_status = f.catalog_status;
    if (f.lat_min !== null) payload.lat_min = f.lat_min;
    if (f.lat_max !== null) payload.lat_max = f.lat_max;
    if (f.lon_min !== null) payload.lon_min = f.lon_min;
    if (f.lon_max !== null) payload.lon_max = f.lon_max;

    try {
      const data = await this.apiFetch("/api/library/stacks", {
        method: "POST",
        body: payload,
      });
      if (epoch !== this._queryEpoch) return;
      this._excludedStackCount = Number(data?.excluded_count || 0);
      this._pairedCount = Number(data?.paired_count || 0);
      this.stackData = this._applyUnstackedPathsToStackData(
        data || { entries: [], stack_count: 0, stacked_items: 0, total_items: 0, took_ms: 0 }
      );
      const flat = [];
      for (const entry of Array.isArray(this.stackData.entries) ? this.stackData.entries : []) {
        if (entry.kind === "stack" && Array.isArray(entry.items)) {
          for (const it of entry.items) flat.push(it);
        } else if (entry.item) {
          flat.push(entry.item);
        }
      }
      this.items = flat;
      this.total = flat.length;
      this.tookMs = Number(this.stackData.took_ms || 0);
      if (this.items.length > 0) {
        if (!this.focusedPath || !this.items.some((it) => it.path === this.focusedPath)) {
          this.focusedPath = this.items[0].path || null;
        }
      } else {
        this.focusedPath = null;
      }
      this._syncStackBarUi();
      this.renderGrid();
      this.renderStatusBar();
      this.renderPagination();
      this._updateToolbarButtons();
      this._updateClearFiltersButton();
      if (this.inspectorOpen) {
        this.renderInspector();
      }
    } catch (err) {
      if (epoch !== this._queryEpoch) return;
      this.showToast(`Similar stacking failed: ${err.message}`, "error");
    } finally {
      if (epoch === this._queryEpoch) {
        this.loadingQuery = false;
      }
    }
  }

  toggleStackExpanded(stackId) {
    if (!stackId) return;
    if (this.expandedStackIds.has(stackId)) this.expandedStackIds.delete(stackId);
    else this.expandedStackIds.add(stackId);
    this.renderGrid();
  }

  expandAllStacks() {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    for (const e of entries) {
      if (e.kind === "stack" && e.stack_id) this.expandedStackIds.add(String(e.stack_id));
    }
    this.renderGrid();
  }

  collapseAllStacks() {
    this.expandedStackIds.clear();
    this.renderGrid();
  }

  pinStackCover(stackId, path) {
    if (!stackId || !path) return;
    this._stackCoverOverride.set(String(stackId), String(path));
    this.renderGrid();
    this.showToast("Updated stack cover photo", "success");
  }

  _persistUnstackedPaths() {
    try {
      const arr = [...this._unstackedPaths].slice(-5000);
      localStorage.setItem("glassbox_unstacked_paths", JSON.stringify(arr));
    } catch {
      // Ignore storage errors
    }
  }

  _applyUnstackedPathsToStackData(rawData) {
    const base = rawData || { entries: [], stack_count: 0, stacked_items: 0, total_items: 0, took_ms: 0 };
    if (!this._unstackedPaths || this._unstackedPaths.size === 0 || !Array.isArray(base.entries)) {
      return base;
    }
    const onlyStacks = Boolean(this.stackOnly);
    const nextEntries = [];
    let stackCount = 0;
    let stackedItems = 0;

    for (const entry of base.entries) {
      if (entry.kind !== "stack" || !Array.isArray(entry.items)) {
        nextEntries.push(entry);
        continue;
      }
      const remaining = [];
      const detached = [];
      for (const it of entry.items) {
        const p = String(it?.path || it?.canonical_path || "");
        if (p && this._unstackedPaths.has(p)) {
          detached.push(it);
        } else {
          remaining.push(it);
        }
      }
      if (detached.length === 0) {
        nextEntries.push(entry);
        stackCount++;
        stackedItems += entry.items.length;
        continue;
      }
      if (remaining.length >= 2) {
        const sid = String(entry.stack_id || "");
        if (sid && this._unstackedPaths.has(this._stackCoverOverride.get(sid) || "")) {
          this._stackCoverOverride.delete(sid);
        }
        nextEntries.push({
          ...entry,
          count: remaining.length,
          cover_path: remaining[0]?.path || entry.cover_path,
          items: remaining,
        });
        stackCount++;
        stackedItems += remaining.length;
      } else {
        if (entry.stack_id) {
          this.expandedStackIds.delete(String(entry.stack_id));
          this._stackCoverOverride.delete(String(entry.stack_id));
        }
        if (!onlyStacks) {
          for (const rem of remaining) {
            nextEntries.push({ kind: "single", item: rem });
          }
        }
      }
      if (!onlyStacks) {
        for (const det of detached) {
          nextEntries.push({ kind: "single", item: det });
        }
      }
    }

    return {
      ...base,
      entries: nextEntries,
      stack_count: stackCount,
      stacked_items: stackedItems,
    };
  }

  unstackPhotoFromStack(stackId, path) {
    if (!path || !this.stackData) return;
    const targetPath = String(path);
    this._unstackedPaths.add(targetPath);
    this._persistUnstackedPaths();
    this._excludedStackCount = Math.max(this._excludedStackCount + 1, this._unstackedPaths.size);
    if (stackId && this._stackCoverOverride.get(String(stackId)) === targetPath) {
      this._stackCoverOverride.delete(String(stackId));
    }
    this.stackData = this._applyUnstackedPathsToStackData(this.stackData);
    const flat = [];
    for (const entry of Array.isArray(this.stackData.entries) ? this.stackData.entries : []) {
      if (entry.kind === "stack" && Array.isArray(entry.items)) {
        for (const it of entry.items) flat.push(it);
      } else if (entry.item) {
        flat.push(entry.item);
      }
    }
    this.items = flat;
    this.total = flat.length;
    this._syncStackBarUi();
    this.renderGrid();
    this.renderStatusBar();
    this.showToast(`Detached ${getBasename(targetPath)} from stack`, "info");
    this.apiFetch("/api/library/stacks/unstack", {
      method: "POST",
      body: { path: targetPath },
    })
      .then((res) => {
        if (typeof res?.excluded_count === "number") {
          this._excludedStackCount = Number(res.excluded_count);
          this._syncStackBarUi();
        }
      })
      .catch((err) => {
        this.showToast(`Failed to persist unstack: ${err.message}`, "warning");
      });
  }

  async resetUnstackedPhotos() {
    const prevCount = this._excludedStackCount;
    try {
      const res = await this.apiFetch("/api/library/stacks/unstack", {
        method: "DELETE",
      });
      this._unstackedPaths.clear();
      try {
        localStorage.removeItem("glassbox_unstacked_paths");
      } catch {
        // Ignore storage errors
      }
      this._excludedStackCount = 0;
      this._syncStackBarUi();
      await this.queryStacks();
      const restored = Number(res?.cleared ?? prevCount);
      this.showToast(
        `Restored ${restored} unstacked ${restored === 1 ? "photo" : "photos"} to stacks`,
        "success"
      );
    } catch (err) {
      this.showToast(`Failed to restore unstacked photos: ${err.message}`, "error");
    }
  }

  pickBestInStack(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    if (entry.bracket_protected) {
      const bLabel = String(entry.bracket_label || "HDR / Focus-Stack");
      this.showToast(
        `🔒 Protected ${bLabel} set — frames are needed together for merging (auto-reject blocked)`,
        "warning"
      );
      return;
    }
    const ordered = this._getOrderedStackItems(entry);
    if (ordered.length < 2) return;
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    const coverPath = paths[0];
    const restPaths = paths.slice(1);
    const outcome = {
      winnerPaths: this._expandPathsWithPairs([coverPath]),
      sessionPaths: this._expandPathsWithPairs(paths),
      knockedOutPaths: this._expandPathsWithPairs(restPaths),
    };
    this.applySurveyOutcome(outcome);
    this.onBatchSurveyOutcome?.(outcome);
    this.showToast(
      `★ Marked ${getBasename(coverPath)} as Winner and ${restPaths.length} other${restPaths.length === 1 ? "" : "s"} as Rejected`,
      "success"
    );
  }

  async sendBracketStackToCatalog(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = this._expandPathsWithPairs(
      ordered.map((it) => String(it?.path || it?.canonical_path || "")).filter(Boolean)
    );
    if (paths.length < 2) return;
    const kind = String(entry.bracket_kind || "hdr").toLowerCase();
    const label = String(entry.bracket_label || "HDR");
    const tagMap = {
      hdr: "GlassBox|HDR",
      focus_stack: "GlassBox|FocusStack",
      pano: "GlassBox|Pano",
    };
    const groupName = `GlassBox ${label} (${paths.length} frames)`;
    try {
      await this.apiFetch("/api/catalog/export-actions", {
        method: "POST",
        body: {
          include_picks: false,
          include_rejects: false,
          include_labels: false,
          include_groups: true,
          include_tags: true,
          groups: [{ leader: paths[0], members: paths.slice(1), label: groupName }],
          tags: [{ tag: tagMap[kind] || "GlassBox|Bracket", paths }],
        },
      });
      this.showToast(
        `↗ Queued ${label} set (${paths.length} frames) as group for darktable / Lightroom bridge`,
        "success"
      );
    } catch (err) {
      this.showToast(`Failed to queue ${label} set: ${err?.message || "request failed"}`, "error");
    }
  }

  autoCullVisibleStacks() {
    const entries = Array.isArray(this.stackData?.entries) ? this.stackData.entries : [];
    const stackEntries = entries.filter((e) => e.kind === "stack");
    const newWinners = [];
    const newLosers = [];
    const affected = new Set();
    let stackCount = 0;
    let skippedProtected = 0;

    const planned = [];
    for (const entry of stackEntries) {
      if (entry.bracket_protected) {
        skippedProtected++;
        continue;
      }
      const ordered = this._getOrderedStackItems(entry);
      const paths = ordered.map((it) => String(it?.path || it?.canonical_path || "")).filter(Boolean);
      if (paths.length < 2) continue;
      planned.push(paths);
    }
    if (planned.length === 0) {
      if (skippedProtected > 0) {
        this.showToast(
          `🔒 Protected ${skippedProtected} HDR / Focus-Stack / Pano set${skippedProtected === 1 ? "" : "s"} — skipped by Auto-Cull`,
          "info"
        );
      } else {
        this.showToast("No visible multi-photo stacks to auto-cull", "info");
      }
      return;
    }

    this._lastStackCullSnapshot = {
      winners: [...this.winnerPaths],
      losers: [...this.loserPaths],
    };

    for (const paths of planned) {
      stackCount++;
      const coverExpanded = this._expandPathsWithPairs([paths[0]]);
      const restExpanded = this._expandPathsWithPairs(paths.slice(1));
      for (const cp of coverExpanded) {
        this.winnerPaths.add(cp);
        this.loserPaths.delete(cp);
        newWinners.push(cp);
        affected.add(cp);
      }
      for (const rp of restExpanded) {
        this.loserPaths.add(rp);
        this.winnerPaths.delete(rp);
        newLosers.push(rp);
        affected.add(rp);
      }
    }

    this.onBatchSurveyOutcome?.({
      winnerPaths: newWinners,
      knockedOutPaths: newLosers,
    });
    const prevSnap = this._lastStackCullSnapshot;
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: [...this.winnerPaths], losers: [...this.loserPaths] },
    }).catch((err) => {
      if (prevSnap) {
        this.setSurveyMarks(prevSnap.winners, prevSnap.losers);
      }
      this.renderStatusBar();
      this._syncStackBarUi();
      this.showToast(`Auto-cull save failed: ${err?.message || "request failed"}`, "error");
    });

    if (!this.patchCardsInPlace(affected) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._syncStackBarUi();
    this.loadFacets();
    const protectedSuffix =
      skippedProtected > 0
        ? ` · 🔒 ${skippedProtected} HDR/Focus/Pano set${skippedProtected === 1 ? "" : "s"} protected`
        : "";
    this.showToast(
      `Auto-culled ${stackCount} stack${stackCount === 1 ? "" : "s"}: ${newWinners.length} ★ Winner${newWinners.length === 1 ? "" : "s"}, ${newLosers.length} Reject${newLosers.length === 1 ? "" : "s"}${protectedSuffix} (Ctrl+Z to undo)`,
      "success"
    );
  }

  undoAutoCullStacks() {
    if (!this._lastStackCullSnapshot) return false;
    const snap = this._lastStackCullSnapshot;
    this._lastStackCullSnapshot = null;
    this.setSurveyMarks(snap.winners, snap.losers);
    this.apiFetch("/api/survey/marks", {
      method: "PUT",
      body: { winners: snap.winners, losers: snap.losers },
    }).catch(() => {});
    this._syncStackBarUi();
    this.loadFacets();
    this.showToast("Undid Auto-Cull Stacks — restored previous Winner/Reject marks", "info");
    return true;
  }

  openStackInSurvey(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (paths.length < 2) return;
    this.onOpenSurvey?.(paths, `Similar Stack (${paths.length} photos)`);
  }

  compareStackTop2(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (paths.length < 2) return;
    this.onComparePair?.(paths);
  }

  toggleSelectStack(stackId) {
    const entry = this._findStackEntry(stackId);
    if (!entry) return;
    const ordered = this._getOrderedStackItems(entry);
    const paths = ordered.map((it) => String(it.path || "")).filter(Boolean);
    if (!paths.length) return;
    const allSelected = paths.every((p) => this.selectedPaths.has(p));
    if (allSelected) {
      for (const p of paths) this.selectedPaths.delete(p);
    } else {
      for (const p of paths) this.selectedPaths.add(p);
    }
    if (!this.patchCardsInPlace(paths) && !this._hasPendingGridChunks()) {
      this.renderGrid();
    }
    this.renderStatusBar();
    this._updateToolbarButtons();
  }

  }

  for (const name of Object.getOwnPropertyNames(_LibraryStacksMixin.prototype)) {
    if (name === "constructor") continue;
    const desc = Object.getOwnPropertyDescriptor(_LibraryStacksMixin.prototype, name);
    if (desc) Object.defineProperty(LibraryViewClass.prototype, name, desc);
  }
}
