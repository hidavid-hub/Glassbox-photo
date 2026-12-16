/**
 * DupFinder Pro — Session Results Renderer Controller (Zero-Build ES Module)
 *
 * Manages Session mode result rendering:
 *  - 60-FPS virtualized duplicate-set list rendering & thumbnail prefetching
 *  - Duplicate set cards & file rows with metadata badges/pills
 *  - Photo grid cards & mode banners (Reverse Image, Keywords, Highlights, All Photos, Duplicate Grid)
 *  - Optional Grid pagination bar with persistent Show All toggle (`session_show_all`)
 *  - Empty-folders results & Quick-Start empty states
 *
 * Strict CSP compliant: zero inline event handlers, zero window.alert/confirm/prompt.
 */
import { formatBitrate, formatDuration, isAudioMeta } from "./compare.js";
import {
  escapeHtml,
  formatBlinkTooltip,
  formatBytes,
  formatEyeFocusTooltip,
  getFileBasename,
  renderXmpTagPillsHtml,
} from "./utils.js";

const VIRTUAL_OVERSCAN = 4;
const PREFETCH_SETS_AHEAD = 5;
const SESSION_GRID_PAGE_SIZE = 120;

export function isExposureIssueMeta(m) {
  const st = String(m?.exposure_status || "").toLowerCase();
  return st === "overexposed" || st === "underexposed" || st === "backlit";
}

export function hasClutterMeta(m) {
  return Boolean(String(m?.clutter_type || "").trim());
}

export function formatExposureLabel(status) {
  const map = {
    overexposed: "Overexposed",
    underexposed: "Underexposed",
    backlit: "Backlit",
    balanced: "Balanced",
  };
  return map[String(status || "").toLowerCase()] || "";
}

export function formatClutterLabel(type) {
  const raw = String(type || "").trim().toLowerCase();
  if (!raw) return "";
  const map = {
    screenshot: "Screenshot",
    document: "Document",
    meme: "Meme",
    pocket_shot: "Pocket Shot",
    motion_blur: "Motion Blur",
  };
  return map[raw] || raw.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function formatSensitivityLabel(sensitivity) {
  const s = String(sensitivity || "balanced").toLowerCase();
  if (s === "strict") return "Strict";
  if (s === "broad") return "Broad";
  return "Balanced";
}

/**
 * Create the Session Results Renderer controller.
 *
 * @param {object} deps
 */
export function createResultsViewController({
  el,
  state,
  virtualList,
  prefetchedThumbs,
  videoExts,
  getVisibleSets,
  getRenderLightroomPillsHtml,
  resolveKeywordTerms,
  renderKeywordParsedChipsHtml,
  updateQuickFilterBar,
  updateResultFilterChips,
  clearInspector,
  deleteSelectedEmptyFolders,
  saveSettingsPatch,
}) {
  function getVirtualMetrics() {
    if (state.density === "compact") {
      return { headerH: 34, rowH: 49, gap: 8, pad: 10 };
    }
    return { headerH: 40, rowH: 81, gap: 12, pad: 14 };
  }

  function estimateSetHeight(dupSet, metrics) {
    const rowCount = Array.isArray(dupSet?.metas) ? dupSet.metas.length : 0;
    return metrics.headerH + rowCount * metrics.rowH;
  }

  function rebuildVirtualOffsets() {
    const metrics = getVirtualMetrics();
    const visibleSets = getVisibleSets();
    const n = visibleSets.length;
    const offsets = new Float64Array(n + 1);
    let y = 0;
    for (let i = 0; i < n; i++) {
      offsets[i] = y;
      y += estimateSetHeight(visibleSets[i], metrics);
      if (i < n - 1) y += metrics.gap;
    }
    offsets[n] = y;
    virtualList.offsets = offsets;
    virtualList.totalHeight = y;
  }

  function findFirstVisibleSetIndex(scrollTop) {
    const offsets = virtualList.offsets;
    const n = getVisibleSets().length;
    if (n === 0) return 0;
    let lo = 0;
    let hi = n - 1;
    while (lo < hi) {
      const mid = (lo + hi + 1) >>> 1;
      if (offsets[mid] <= scrollTop) {
        lo = mid;
      } else {
        hi = mid - 1;
      }
    }
    return lo;
  }

  function mountVirtualContainer() {
    if (virtualList.mounted && virtualList.itemsEl && el.resultsList.contains(virtualList.itemsEl)) {
      return;
    }
    el.resultsList.classList.add("virtual-active");
    el.resultsList.innerHTML = `
      <div class="virtual-spacer" id="vlist-top-spacer" style="height:0px;"></div>
      <div class="virtual-items" id="vlist-items"></div>
      <div class="virtual-spacer" id="vlist-bottom-spacer" style="height:0px;"></div>
    `;
    virtualList.topSpacer = document.getElementById("vlist-top-spacer");
    virtualList.itemsEl = document.getElementById("vlist-items");
    virtualList.bottomSpacer = document.getElementById("vlist-bottom-spacer");
    virtualList.mounted = true;
    virtualList.startIdx = -1;
    virtualList.endIdx = -1;
  }

  function unmountVirtualContainer() {
    el.resultsList.classList.remove("virtual-active");
    virtualList.mounted = false;
    virtualList.topSpacer = null;
    virtualList.itemsEl = null;
    virtualList.bottomSpacer = null;
    virtualList.startIdx = -1;
    virtualList.endIdx = -1;
  }

  function renderSetCardHtml(dupSet, idx) {
    const renderLightroomPillsHtml = getRenderLightroomPillsHtml();
    const setNum = idx + 1;
    const bestMeta = dupSet.metas.find((m) => m.is_best) || dupSet.metas[dupSet.best_index] || dupSet.metas[0];
    const bestHasExif = Boolean(bestMeta?.has_exif);
    const selectableNonBestPaths = dupSet.metas
      .filter((m) => m.path !== bestMeta?.path && !m.is_protected)
      .map((m) => m.path);
    const allDupesSelected =
      selectableNonBestPaths.length > 0 && selectableNonBestPaths.every((p) => state.selectedPaths.has(p));

    const isCompareSet = String(state.compareSetId) === String(dupSet.id);
    const burstPill = dupSet.is_burst
      ? `<span class="pill pill-burst" title="Burst photo sequence (&le; 3s EXIF)">BURST</span>`
      : "";

    const rowsHtml = dupSet.metas
      .map((meta) => {
        const isProtected = Boolean(meta.is_protected);
        const isSelected = !isProtected && state.selectedPaths.has(meta.path);
        const isFocused = state.focusedPath === meta.path;
        const isCompareA = isCompareSet && state.compareAPath === meta.path;
        const isCompareB = isCompareSet && state.compareBPath === meta.path && !isCompareA;
        const thumbUrl = `/api/thumbnail?path=${encodeURIComponent(meta.path)}&size=96`;
        const ext = (meta.name.split(".").pop() || "FILE").slice(0, 4).toUpperCase();
        const hasQ = typeof meta.quality_score === "number";
        const qRounded = hasQ ? Math.round(meta.quality_score) : null;
        const abBadge = isCompareA
          ? `<span class="compare-badge compare-badge-a" title="Reference Image A (Left)">A</span>`
          : isCompareB
            ? `<span class="compare-badge compare-badge-b" title="Comparison Image B (Right)">B</span>`
            : "";
        const protectedPill = isProtected
          ? `<span class="pill pill-protected" title="Protected reference folder — cannot be selected or deleted">PROTECTED</span>`
          : "";
        const bestPill = meta.is_best
          ? `<span class="pill pill-best" title="${escapeHtml(meta.best_reason || "Recommended keeper")}">${hasQ ? `BEST &middot; Q${qRounded}` : "BEST"}</span>`
          : "";
        const qualityPill = !meta.is_best && hasQ
          ? `<span class="pill pill-quality" title="Visual Quality Score">Q${qRounded}</span>`
          : "";
        const exifWarnPill = !meta.is_best && bestHasExif && meta.has_exif === false
          ? `<span class="pill pill-warn" title="EXIF metadata missing">No EXIF</span>`
          : "";
        const blurryPill = meta.is_blurry === true
          ? `<span class="pill pill-blurry" title="Low sharpness detected (Soft / Blurry)">Soft / Blurry</span>`
          : "";
        const blinkPill = meta.is_blink === true
          ? `<span class="pill pill-blink" title="${escapeHtml(formatBlinkTooltip(meta))}">Eyes Closed</span>`
          : "";
        const smilePill = meta.any_smiling === true
          ? `<span class="pill pill-smile" title="Smile detected (MediaPipe facial landmarks)">Smile</span>`
          : "";
        const eyeContactPill = meta.any_looking_at_camera === true
          ? `<span class="pill pill-eye-contact" title="Subject looking directly at camera">Eye Contact</span>`
          : "";
        const talkingPill = meta.any_mouth_open === true
          ? `<span class="pill pill-talking" title="Open mouth / talking detected">Talking</span>`
          : "";
        const winkPill = meta.any_wink === true
          ? `<span class="pill pill-wink" title="Wink detected">Wink</span>`
          : "";
        const exposurePill = isExposureIssueMeta(meta)
          ? `<span class="pill pill-exposure" title="Exposure check: ${escapeHtml(formatExposureLabel(meta.exposure_status))}">${escapeHtml(formatExposureLabel(meta.exposure_status))}</span>`
          : "";
        const tiltedPill = meta.is_tilted_horizon === true
          ? `<span class="pill pill-tilted" title="Tilted horizon (${Math.abs(Number(meta.horizon_tilt_deg || 0)).toFixed(1)}°)">Tilt ${Math.abs(Number(meta.horizon_tilt_deg || 0)).toFixed(1)}&deg;</span>`
          : "";
        const clutterPill = hasClutterMeta(meta)
          ? `<span class="pill pill-clutter" title="AI Clutter: ${escapeHtml(formatClutterLabel(meta.clutter_type))}">${escapeHtml(formatClutterLabel(meta.clutter_type))}</span>`
          : "";
        const eyeFocusPill = meta.is_eye_focus === true
          ? `<span class="pill pill-eye-focus" title="${escapeHtml(formatEyeFocusTooltip(meta))}">Eye Focus</span>`
          : "";
        const pickReasonPill = typeof meta.pick_reason === "string" && meta.pick_reason.trim()
          ? `<span class="pill pill-highlight" title="${escapeHtml(meta.pick_reason.trim())}">${escapeHtml(meta.pick_reason.trim())}</span>`
          : "";
        const lrPills = renderLightroomPillsHtml ? renderLightroomPillsHtml(meta, false) : "";
        const xmpTagPills = renderXmpTagPillsHtml(meta, false);
        const isAudio = state.mode === "audio" || isAudioMeta(meta);
        const isVideo = !isAudio && (typeof meta.duration === "number" || videoExts.has(ext));
        const videoPill = isVideo ? `<span class="pill pill-video">VIDEO</span>` : "";
        const audioCodecLabel = String(meta.codec || ext || "AUDIO").toUpperCase();
        const audioCodecPill = isAudio
          ? `<span class="pill ${meta.lossless ? "pill-audio-lossless" : "pill-audio-lossy"}" title="${meta.lossless ? "Lossless Audio" : "Audio Codec"}">${escapeHtml(audioCodecLabel)}</span>`
          : "";
        const bitratePill = isAudio && typeof meta.bitrate === "number" && meta.bitrate > 0
          ? `<span class="pill pill-meta" title="Audio Bitrate">${escapeHtml(formatBitrate(meta.bitrate))}</span>`
          : "";
        const durPill = typeof meta.duration === "number"
          ? `<span class="pill pill-meta" title="${isAudio ? "Audio Duration" : "Video Duration"}">${escapeHtml(formatDuration(meta.duration))}</span>`
          : "";
        const simPill = typeof meta.similarity === "number" ? `<span class="pill pill-sim">${meta.similarity.toFixed(1)}%</span>` : "";
        const resPill = !isAudio && Array.isArray(meta.resolution) && meta.resolution.length === 2 && meta.resolution[0]
          ? `<span class="pill pill-meta">${meta.resolution[0]}&times;${meta.resolution[1]}</span>`
          : "";
        const sizePill = `<span class="pill pill-meta">${escapeHtml(formatBytes(meta.size))}</span>`;
        const thumbHtml = isAudio
          ? `<div class="file-thumb-wrap file-thumb-audio" title="Double-click to open file"><span class="audio-icon-glyph">&#9834;</span></div>`
          : `
            <div class="file-thumb-wrap" title="Double-click to open file">
              <img class="file-thumb" src="${thumbUrl}" loading="lazy" alt=""
                   data-img-fallback="next" />
              <span class="file-thumb-fallback hidden">${escapeHtml(ext)}</span>
            </div>
          `;
        const pinABtn = `
          <button type="button" class="btn-pin-a ${isCompareA ? "is-pinned" : ""}"
                  data-pin-a="${escapeHtml(meta.path)}"
                  title="Pin as A (Left reference) — or Shift+Click">
            ${isCompareA ? "A" : "Pin A"}
          </button>
        `;

        const isSurveyWinner = Boolean(state.surveyWinners?.has(meta.path));
        const isSurveyLoser = Boolean(state.surveyLosers?.has(meta.path));
        const surveyOutcomePill = isSurveyWinner
          ? `<button type="button" class="badge badge-winner is-winner-toggle" data-toggle-winner="${escapeHtml(meta.path)}" title="Click to remove ★ Winner">&#9733; WINNER &times;</button>`
          : isSurveyLoser
            ? `<button type="button" class="badge badge-loser is-winner-toggle" data-toggle-loser="${escapeHtml(meta.path)}" title="Click to remove Rejected">Rejected &times;</button>`
            : "";

        return `
          <div class="file-row ${isSelected ? "selected" : ""} ${isFocused ? "focused" : ""} ${isCompareA ? "is-compare-a" : ""} ${isCompareB ? "is-compare-b" : ""} ${isProtected ? "is-protected" : ""} ${isSurveyWinner ? "is-survey-winner" : ""} ${isSurveyLoser ? "is-survey-loser" : ""}"
               data-path="${escapeHtml(meta.path)}"
               data-set-id="${escapeHtml(dupSet.id)}"
               data-protected="${isProtected ? "1" : "0"}">
            <input type="checkbox" class="file-checkbox" ${isSelected ? "checked" : ""} ${isProtected ? "disabled" : ""}
                   aria-label="${isProtected ? "Protected: " : "Select "}${escapeHtml(meta.name)}" />
            ${thumbHtml}
            <div class="file-info">
              <div class="file-top-line">
                ${abBadge}
                <span class="file-name" title="${escapeHtml(meta.path)}">${escapeHtml(meta.name)}</span>
                ${surveyOutcomePill}${protectedPill}${bestPill}${pickReasonPill}${audioCodecPill}${bitratePill}${videoPill}${qualityPill}${eyeFocusPill}${eyeContactPill}${smilePill}${winkPill}${talkingPill}${blinkPill}${blurryPill}${exposurePill}${tiltedPill}${clutterPill}${lrPills}${xmpTagPills}${exifWarnPill}${simPill}${durPill}${resPill}${sizePill}
              </div>
              <div class="file-dir" title="${escapeHtml(meta.dir)}">${escapeHtml(meta.dir)}</div>
            </div>
            ${pinABtn}
          </div>
        `;
      })
      .join("");

    return `
      <article class="set-card" data-set-idx="${idx}" data-set-id="${escapeHtml(dupSet.id)}">
        <div class="set-card-header">
          <div class="set-card-header-left">
            <span class="set-card-title">Set ${setNum}</span>
            ${burstPill}
            <span class="set-card-subtitle">${dupSet.metas.length} files &middot; ${escapeHtml(formatBytes(dupSet.size))} each</span>
          </div>
          <div class="set-card-header-right">
            <button class="btn btn-xs btn-ignore-set"
                    data-ignore-set="${escapeHtml(dupSet.id)}"
                    title="Not a duplicate — hide this set in future scans">
              Ignore
            </button>
            <button class="btn btn-xs btn-select-dupes ${allDupesSelected ? "active" : ""}"
                    data-select-dupes="${escapeHtml(dupSet.id)}"
                    ${selectableNonBestPaths.length === 0 ? "disabled" : ""}
                    title="Toggle selection of all unprotected duplicates in this set (keeps BEST)">
              ${allDupesSelected ? "Deselect Set" : "Select Dupes"}
            </button>
            <span class="savings-badge">Save ${escapeHtml(formatBytes(dupSet.wasted_space))}</span>
          </div>
        </div>
        <div class="set-card-rows">${rowsHtml}</div>
      </article>
    `;
  }

  function prefetchNextThumbnails(renderEnd) {
    const visibleSets = getVisibleSets();
    if (state.mode === "audio" || state.mode === "empty" || !visibleSets.length) return;
    if (prefetchedThumbs.size > 1500) {
      prefetchedThumbs.clear();
    }
    const limit = Math.min(visibleSets.length, renderEnd + PREFETCH_SETS_AHEAD);
    for (let i = renderEnd; i < limit; i++) {
      const metas = visibleSets[i]?.metas || [];
      for (const meta of metas) {
        if (isAudioMeta(meta)) continue;
        const url = `/api/thumbnail?path=${encodeURIComponent(meta.path)}&size=96`;
        if (prefetchedThumbs.has(url)) continue;
        prefetchedThumbs.add(url);
        const img = new Image();
        img.decoding = "async";
        img.src = url;
      }
    }
  }

  function renderVirtualWindow(force = false) {
    const visibleSets = getVisibleSets();
    if (!virtualList.mounted || state.mode === "empty" || !visibleSets.length) return;
    const n = visibleSets.length;
    const metrics = getVirtualMetrics();
    const scrollTop = Math.max(0, el.resultsList.scrollTop - metrics.pad);
    const viewportH = el.resultsList.clientHeight || 640;

    const firstVisible = findFirstVisibleSetIndex(scrollTop);
    let lastVisible = firstVisible;
    const bottomEdge = scrollTop + viewportH;
    while (lastVisible < n && virtualList.offsets[lastVisible] < bottomEdge) {
      lastVisible++;
    }

    const renderStart = Math.max(0, firstVisible - VIRTUAL_OVERSCAN);
    const renderEnd = Math.min(n, Math.max(firstVisible + 1, lastVisible) + VIRTUAL_OVERSCAN);

    if (!force && renderStart === virtualList.startIdx && renderEnd === virtualList.endIdx) {
      return;
    }

    virtualList.startIdx = renderStart;
    virtualList.endIdx = renderEnd;

    const topHeight = virtualList.offsets[renderStart] || 0;
    const bottomHeight =
      renderEnd < n
        ? Math.max(0, virtualList.totalHeight - (virtualList.offsets[renderEnd] - metrics.gap))
        : 0;

    const prevScrollTop = el.resultsList.scrollTop;
    virtualList.topSpacer.style.height = `${topHeight}px`;
    virtualList.bottomSpacer.style.height = `${bottomHeight}px`;

    const chunks = [];
    for (let i = renderStart; i < renderEnd; i++) {
      chunks.push(renderSetCardHtml(visibleSets[i], i));
    }
    virtualList.itemsEl.innerHTML = chunks.join("");
    if (Math.abs(el.resultsList.scrollTop - prevScrollTop) > 1) {
      el.resultsList.scrollTop = prevScrollTop;
    }
    prefetchNextThumbnails(renderEnd);
  }

  function scheduleVirtualRender() {
    if (!virtualList.mounted || state.mode === "empty" || !getVisibleSets().length) return;
    if (virtualList.rafId !== null) return;
    virtualList.rafId = requestAnimationFrame(() => {
      virtualList.rafId = null;
      renderVirtualWindow(false);
    });
  }

  function renderQuickStartEmptyHtml() {
    const profileCls = state.profiles.length > 0 ? "" : "hidden";
    const sessionCls = state.hasPreviousSession ? "" : "hidden";
    return `
      <div class="empty-state empty-state-quickstart" id="results-empty">
        <div class="empty-state-icon">
          <svg width="42" height="42" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><polyline points="21 15 16 10 5 21"/></svg>
        </div>
        <h3>Ready to Find Duplicates</h3>
        <p>Add one or more folders to scan for exact, visually similar, burst, video, or audio duplicates.</p>
        <div class="quickstart-actions">
          <button type="button" class="btn btn-primary btn-sm" id="btn-empty-add-folder">+ Add Folder</button>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-empty-import-check">Import Check</button>
          <button type="button" class="btn btn-secondary btn-sm ${profileCls}" id="btn-empty-load-profile">Load Profile</button>
          <button type="button" class="btn btn-secondary btn-sm ${sessionCls}" id="btn-empty-restore-session">Restore Session</button>
        </div>
        <div class="quickstart-engines">MobileNetV2 &middot; DINOv2 &middot; CLIP &middot; HEIC/RAW &middot; Video &middot; Audio</div>
      </div>
    `;
  }

  function updateEmptyStateActions() {
    const emptyEl = document.getElementById("results-empty");
    if (!emptyEl) return;
    emptyEl.querySelector("#btn-empty-load-profile")?.classList.toggle("hidden", state.profiles.length === 0);
    emptyEl.querySelector("#btn-empty-restore-session")?.classList.toggle("hidden", !state.hasPreviousSession);
  }

  function getReverseQueryInfo(sets = state.sets) {
    let refMeta = null;
    for (const dupSet of sets || []) {
      const metas = dupSet?.metas || [];
      const byFlag = metas.find((m) => m.is_query);
      if (byFlag) {
        refMeta = byFlag;
        break;
      }
      if (state.queryImagePath) {
        const byPath = metas.find((m) => m.path === state.queryImagePath);
        if (byPath) {
          refMeta = byPath;
          break;
        }
      }
    }
    const path = refMeta?.path || state.queryImagePath || state.queryImageMeta?.path || "";
    const name = refMeta?.name || state.queryImageMeta?.name || getFileBasename(path) || "Reference Image";
    const resolution = Array.isArray(refMeta?.resolution) && refMeta.resolution.length === 2
      ? refMeta.resolution
      : (Array.isArray(state.queryImageMeta?.resolution) && state.queryImageMeta.resolution.length === 2
        ? state.queryImageMeta.resolution
        : null);
    const size = typeof refMeta?.size === "number" ? refMeta.size : (Number(state.queryImageMeta?.size) || 0);
    return { path, name, resolution, size, meta: refMeta };
  }

  function getReverseMatchItems(sets = state.sets) {
    const refInfo = getReverseQueryInfo(sets);
    const items = [];
    for (const dupSet of sets || []) {
      const metas = dupSet?.metas || [];
      for (const meta of metas) {
        if (meta.is_query) continue;
        if (refInfo.path && meta.path === refInfo.path && metas.length > 1) continue;
        items.push({ meta, dupSet });
      }
    }
    return items;
  }

  function getKeywordMatchItems(sets = state.sets) {
    const items = [];
    for (const dupSet of sets || []) {
      const metas = dupSet?.metas || [];
      for (const meta of metas) {
        items.push({ meta, dupSet });
      }
    }
    return items;
  }

  function getHighlightItems(sets = state.sets) {
    const items = [];
    for (const dupSet of sets || []) {
      const metas = dupSet?.metas || [];
      for (const meta of metas) {
        items.push({ meta, dupSet });
      }
    }
    return items;
  }

  function renderHighlightsBannerHtml(matchCount) {
    const targetN = Number(el.inputHighlightCount?.value ?? state.highlightCount) || 25;
    const divPct = Math.round((Number(el.inputHighlightDiversity?.value ?? state.highlightDiversity) || 0) * 100);
    return `
      <div class="highlights-banner" id="highlights-banner">
        <div class="keyword-banner-info">
          <div class="keyword-banner-title-row">
            <span class="highlights-banner-badge">Highlights</span>
            <span class="keyword-banner-query">Best ${targetN} Story Picker</span>
          </div>
          <div class="keyword-banner-sub">
            <span class="keyword-banner-count">${matchCount.toLocaleString()} highlight photo${matchCount === 1 ? "" : "s"} selected</span>
            <span>&middot;</span>
            <span class="keyword-sensitivity-pill">Diversity: ${divPct}%</span>
          </div>
        </div>
      </div>
    `;
  }

  function renderKeywordSearchBannerHtml(matchCount) {
    const info = state.keywordSearchInfo || {};
    const query = String(info.query || state.keywordQuery || "").trim();
    const wasTranslated = Boolean(info.was_translated);
    const translatedText = String(info.translated_query || info.en_query || info.translated || "").trim();
    const sensitivityLabel = formatSensitivityLabel(info.sensitivity || state.keywordSensitivity);
    const { positive, negative } = resolveKeywordTerms(query, info);
    const showTermChips = negative.length > 0 || positive.length > 1;
    const parsedChipsHtml = showTermChips
      ? `<div class="keyword-banner-chips">${renderKeywordParsedChipsHtml(positive, negative)}</div>`
      : "";
    const translatedBadgeHtml = wasTranslated && translatedText
      ? `<span class="keyword-translated-badge" title="Translated query for CLIP">&rarr; ${escapeHtml(translatedText)}</span>`
      : "";
    const sources = Array.isArray(info.search_sources) ? info.search_sources.filter(Boolean) : [];
    const sourcesBadgeHtml = sources.length
      ? `<span>&middot;</span><span class="keyword-sensitivity-pill" title="Matched using ${escapeHtml(sources.join(" + "))}">${escapeHtml(sources.join(" · "))}</span>`
      : "";
    const disabledAttr = state.scanning ? "disabled" : "";

    return `
      <div class="keyword-search-banner" id="keyword-search-banner">
        <div class="keyword-banner-info">
          <div class="keyword-banner-title-row">
            <span class="keyword-banner-badge">Keywords</span>
            <span class="keyword-banner-query" title="${escapeHtml(query)}">${escapeHtml(query || "—")}</span>
            ${translatedBadgeHtml}
          </div>
          ${parsedChipsHtml}
          <div class="keyword-banner-sub">
            <span class="keyword-banner-count">${matchCount.toLocaleString()} matching photo${matchCount === 1 ? "" : "s"}</span>
            <span>&middot;</span>
            <span class="keyword-sensitivity-pill">Sensitivity: ${escapeHtml(sensitivityLabel)}</span>
            ${sourcesBadgeHtml}
          </div>
        </div>
        <div class="keyword-inline-form">
          <input type="text" class="input-text input-compact keyword-inline-input"
                 value="${escapeHtml(query)}"
                 placeholder="Search next keyword…"
                 aria-label="Follow-up keyword search"
                 autocomplete="off" spellcheck="false" ${disabledAttr} />
          <button type="button" class="btn btn-primary btn-xs keyword-inline-btn" data-keyword-inline-submit="1" ${disabledAttr}>Search</button>
        </div>
      </div>
    `;
  }

  function renderGridCardHtml(meta, dupSet, isReverse = false, isKeywords = false, isHighlights = false, isAllPhotos = false) {
    const renderLightroomPillsHtml = getRenderLightroomPillsHtml();
    const isProtected = Boolean(meta.is_protected);
    const isSelected = !isProtected && state.selectedPaths.has(meta.path);
    const isFocused = state.focusedPath === meta.path;
    const ext = (meta.name.split(".").pop() || "FILE").slice(0, 4).toUpperCase();
    const isAudio = state.mode === "audio" || isAudioMeta(meta);
    const thumbUrl = `/api/thumbnail?path=${encodeURIComponent(meta.path)}&size=240`;
    const pickReason = typeof meta.pick_reason === "string" ? meta.pick_reason.trim() : "";

    const topLeftHtml = isProtected
      ? `<span class="grid-card-top-left" title="Protected reference folder — cannot be selected or deleted"><span class="grid-card-lock" aria-label="Protected">&#128274;</span></span>`
      : `<span class="grid-card-top-left"><input type="checkbox" class="file-checkbox" ${isSelected ? "checked" : ""} aria-label="Select ${escapeHtml(meta.name)}" /></span>`;

    const pills = [];
    if (typeof meta.similarity === "number" && !isAllPhotos) {
      pills.push(`<span class="grid-card-pill is-sim" title="${isKeywords ? "Keyword Relevance" : "Visual Similarity"}">${meta.similarity.toFixed(1)}%</span>`);
    }
    const sharpText =
      typeof meta.sharpness === "number" && Number.isFinite(meta.sharpness) && meta.sharpness > 0
        ? `Sharpness ${Math.round(meta.sharpness)}`
        : "";
    if (isHighlights && typeof meta.quality_score === "number") {
      const qTip = [pickReason || "Highlight Pick", sharpText].filter(Boolean).join(" · ");
      pills.push(`<span class="grid-card-pill is-highlight" title="${escapeHtml(qTip)}">Q${Math.round(meta.quality_score)}</span>`);
    } else if (meta.is_best && !isReverse && !isKeywords && !isHighlights && !isAllPhotos) {
      pills.push(`<span class="grid-card-pill is-best" title="${escapeHtml(meta.best_reason || "Recommended keeper")}">BEST</span>`);
    }
    if (meta.is_eye_focus === true) {
      pills.push(`<span class="grid-card-pill is-eye-focus" title="${escapeHtml(formatEyeFocusTooltip(meta))}">Eye Focus</span>`);
    }
    if (meta.any_looking_at_camera === true) {
      pills.push(`<span class="grid-card-pill is-eye-contact" title="Subject looking directly at camera">Eye Contact</span>`);
    }
    if (meta.any_smiling === true) {
      pills.push(`<span class="grid-card-pill is-smile" title="Smile detected (MediaPipe facial landmarks)">Smile</span>`);
    }
    if (meta.any_wink === true) {
      pills.push(`<span class="grid-card-pill is-wink" title="Wink detected">Wink</span>`);
    }
    if (meta.any_mouth_open === true) {
      pills.push(`<span class="grid-card-pill is-talking" title="Open mouth / talking detected">Talking</span>`);
    }
    if (meta.is_blink === true) {
      pills.push(`<span class="grid-card-pill is-blink" title="${escapeHtml(formatBlinkTooltip(meta))}">Eyes Closed</span>`);
    }
    if (meta.is_blurry === true) {
      const blurTip = sharpText
        ? `Low sharpness detected (${sharpText})`
        : "Low sharpness detected (Soft / Blurry)";
      pills.push(`<span class="grid-card-pill is-blurry" title="${escapeHtml(blurTip)}">Soft / Blurry</span>`);
    }
    if (isExposureIssueMeta(meta)) {
      const expLbl = formatExposureLabel(meta.exposure_status);
      pills.push(`<span class="grid-card-pill is-exposure" title="Exposure check: ${escapeHtml(expLbl)}">${escapeHtml(expLbl)}</span>`);
    }
    if (meta.is_tilted_horizon === true) {
      const deg = Math.abs(Number(meta.horizon_tilt_deg || 0)).toFixed(1);
      pills.push(`<span class="grid-card-pill is-tilted" title="Tilted horizon (${deg}°)">Tilt ${deg}&deg;</span>`);
    }
    if (hasClutterMeta(meta)) {
      const clutterLbl = formatClutterLabel(meta.clutter_type);
      pills.push(`<span class="grid-card-pill is-clutter" title="AI Clutter: ${escapeHtml(clutterLbl)}">${escapeHtml(clutterLbl)}</span>`);
    }
    const lrGridPills = renderLightroomPillsHtml ? renderLightroomPillsHtml(meta, true) : "";
    if (lrGridPills) {
      pills.push(lrGridPills);
    }
    if (isAllPhotos && Array.isArray(meta.people) && meta.people.length > 0) {
      const seenPeople = new Set();
      const uniquePeople = [];
      for (const p of meta.people) {
        const nm = String(p?.name || "").trim();
        if (!nm) continue;
        const key = String(p?.person_id || nm.toLowerCase());
        if (seenPeople.has(key)) continue;
        seenPeople.add(key);
        uniquePeople.push({ name: nm, is_priority: Boolean(p?.is_priority) });
      }
      const visiblePeople = uniquePeople.slice(0, 2);
      for (const p of visiblePeople) {
        const lbl = p.is_priority ? `★ ${p.name}` : p.name;
        pills.push(
          `<span class="grid-card-pill is-person ${p.is_priority ? "is-priority" : ""}" title="Person: ${escapeHtml(p.name)}">${escapeHtml(lbl)}</span>`
        );
      }
      if (uniquePeople.length > 2) {
        const extraNames = uniquePeople
          .slice(2)
          .map((p) => p.name)
          .join(", ");
        pills.push(
          `<span class="grid-card-pill is-person" title="${escapeHtml(extraNames)}">+${uniquePeople.length - 2}</span>`
        );
      }
    }
    const isSurveyWinner = Boolean(state.surveyWinners?.has(meta.path));
    const isSurveyLoser = Boolean(state.surveyLosers?.has(meta.path));
    if (isSurveyWinner) {
      pills.unshift(`<button type="button" class="grid-card-pill is-winner-pill is-winner-toggle" data-toggle-winner="${escapeHtml(meta.path)}" title="Click to remove ★ Winner">&#9733; WINNER &times;</button>`);
    } else if (isSurveyLoser) {
      pills.unshift(`<button type="button" class="grid-card-pill is-loser-pill is-winner-toggle" data-toggle-loser="${escapeHtml(meta.path)}" title="Click to remove Rejected">Rejected &times;</button>`);
    }
    const topRightHtml = pills.length
      ? `<span class="grid-card-top-right">${pills.join("")}</span>`
      : "";

    const mediaHtml = isAudio
      ? `<span class="audio-icon-glyph">&#9834;</span>`
      : `
        <img class="grid-card-thumb" src="${thumbUrl}" loading="lazy" alt="${escapeHtml(meta.name)}"
             data-img-fallback="next" />
        <span class="grid-card-fallback hidden">${escapeHtml(ext)}</span>
      `;

    const metaParts = [formatBytes(meta.size)];
    if (!isAudio && Array.isArray(meta.resolution) && meta.resolution.length === 2 && meta.resolution[0]) {
      metaParts.push(`${meta.resolution[0]}\u00d7${meta.resolution[1]}`);
    } else if (typeof meta.duration === "number") {
      metaParts.push(formatDuration(meta.duration));
    }

    const pickReasonHtml = pickReason
      ? `<div class="grid-card-pick-reason" title="${escapeHtml(pickReason)}">${escapeHtml(pickReason)}</div>`
      : "";
    const xmpGridPills = renderXmpTagPillsHtml(meta, true);
    const xmpGridRowHtml = xmpGridPills
      ? `<div class="grid-card-tags">${xmpGridPills}</div>`
      : "";

    const cardTitleParts = [meta.path];
    if (pickReason) cardTitleParts.push(pickReason);
    if (sharpText) cardTitleParts.push(sharpText);

    const ratingNum = Number(meta.xmp_rating || meta.lr_rating || 0);
    const curLabel = String(meta.xmp_label || "").trim().toLowerCase();
    const starBtnsHtml = [1, 2, 3, 4, 5]
      .map(
        (s) =>
          `<button type="button" class="lib-q-star ${ratingNum >= s ? "is-on" : ""}" data-sess-quick-star="${s}" data-sess-path="${escapeHtml(meta.path)}" title="Set ${s}★ (click active to clear)">&#9733;</button>`
      )
      .join("");
    const colorDotsHtml = ["Red", "Yellow", "Green", "Blue", "Purple"]
      .map(
        (lbl) =>
          `<button type="button" class="lib-q-dot lib-q-dot-${lbl.toLowerCase()} ${curLabel === lbl.toLowerCase() ? "is-on" : ""}" data-sess-quick-label="${lbl}" data-sess-path="${escapeHtml(meta.path)}" title="Label: ${lbl} (click active to clear)" aria-label="${lbl} label"></button>`
      )
      .join("");
    const hoverControlsHtml = isAudio
      ? ""
      : `
          <button type="button" class="lib-card-enlarge-btn" data-sess-enlarge="${escapeHtml(meta.path)}" title="View Large (Fullscreen Loupe)">&#x26F6;</button>
          <div class="lib-card-hover-bar" aria-label="Quick Rating, Label and Tags">
            <span class="lib-q-stars">${starBtnsHtml}</span>
            <span class="lib-q-dots">${colorDotsHtml}</span>
            <button type="button" class="lib-q-tag-btn" data-sess-quick-xmp="${escapeHtml(meta.path)}" title="Edit XMP Metadata &amp; Tags">Tag</button>
          </div>
        `;

    return `
      <article class="grid-card ${isSelected ? "selected" : ""} ${isFocused ? "focused" : ""} ${isProtected ? "is-protected" : ""} ${isSurveyWinner ? "is-survey-winner" : ""} ${isSurveyLoser ? "is-survey-loser" : ""}"
               data-path="${escapeHtml(meta.path)}"
               data-set-id="${escapeHtml(dupSet.id)}"
               data-protected="${isProtected ? "1" : "0"}"
               title="${escapeHtml(cardTitleParts.join("\n"))}">
        <div class="grid-card-media">
          ${topLeftHtml}
          ${topRightHtml}
          ${mediaHtml}
          ${hoverControlsHtml}
        </div>
        <div class="grid-card-footer">
          <span class="grid-card-name" title="${escapeHtml(meta.path)}">${escapeHtml(meta.name)}</span>
          <span class="grid-card-meta">${escapeHtml(metaParts.join(" · "))}</span>
          ${pickReasonHtml}
          ${xmpGridRowHtml}
        </div>
      </article>
    `;
  }

  function paginateSessionItems(list, unitLabel = "items") {
    const total = list.length;
    if (total <= SESSION_GRID_PAGE_SIZE) {
      return { slice: list, paginationHtml: "", totalPages: 1 };
    }
    const showAll = Boolean(state.sessionShowAll);
    if (showAll) {
      const paginationHtml = `
        <div class="lib-pagination session-pagination" id="session-pagination">
          <span class="lib-page-label">Showing all ${total.toLocaleString()} ${escapeHtml(unitLabel)}</span>
          <span class="lib-page-sep" aria-hidden="true"></span>
          <button type="button" class="btn btn-secondary btn-xs active" id="btn-session-show-all-toggle" aria-pressed="true" title="Switch back to ${SESSION_GRID_PAGE_SIZE} ${escapeHtml(unitLabel)} per page">Pages (${SESSION_GRID_PAGE_SIZE})</button>
        </div>
      `;
      return { slice: list, paginationHtml, totalPages: 1 };
    }

    const totalPages = Math.max(1, Math.ceil(total / SESSION_GRID_PAGE_SIZE));
    const pageIdx = Math.max(0, Math.min(totalPages - 1, Number(state.sessionGridPage) || 0));
    state.sessionGridPage = pageIdx;
    const start = pageIdx * SESSION_GRID_PAGE_SIZE;
    const slice = list.slice(start, start + SESSION_GRID_PAGE_SIZE);
    const paginationHtml = `
      <div class="lib-pagination session-pagination" id="session-pagination">
        <button type="button" class="btn btn-secondary btn-xs" id="btn-session-prev" ${pageIdx <= 0 ? "disabled" : ""}>&larr; Prev</button>
        <span class="lib-page-label">Page ${pageIdx + 1} of ${totalPages} (${total.toLocaleString()} ${escapeHtml(unitLabel)})</span>
        <button type="button" class="btn btn-secondary btn-xs" id="btn-session-next" ${pageIdx + 1 >= totalPages ? "disabled" : ""}>Next &rarr;</button>
        <span class="lib-page-sep" aria-hidden="true"></span>
        <button type="button" class="btn btn-secondary btn-xs" id="btn-session-show-all-toggle" aria-pressed="false" title="Show all ${total.toLocaleString()} ${escapeHtml(unitLabel)} at once">Show All (${total.toLocaleString()})</button>
      </div>
    `;
    return { slice, paginationHtml, totalPages };
  }

  function bindSessionPaginationEvents(totalPages) {
    const bar = el.resultsList?.querySelector("#session-pagination");
    if (!bar) return;
    bar.querySelector("#btn-session-prev")?.addEventListener("click", () => {
      state.sessionGridPage = Math.max(0, (Number(state.sessionGridPage) || 0) - 1);
      if (el.resultsList) el.resultsList.scrollTop = 0;
      renderResults();
    });
    bar.querySelector("#btn-session-next")?.addEventListener("click", () => {
      state.sessionGridPage = Math.min(totalPages - 1, (Number(state.sessionGridPage) || 0) + 1);
      if (el.resultsList) el.resultsList.scrollTop = 0;
      renderResults();
    });
    bar.querySelector("#btn-session-show-all-toggle")?.addEventListener("click", () => {
      state.sessionShowAll = !state.sessionShowAll;
      state.sessionGridPage = 0;
      saveSettingsPatch?.({ session_show_all: state.sessionShowAll });
      if (el.resultsList) el.resultsList.scrollTop = 0;
      renderResults();
    });
  }

  function renderGridResults(visibleSets) {
    unmountVirtualContainer();
    el.resultsList.classList.add("grid-view-active");

    if (state.mode === "reverse") {
      const refInfo = getReverseQueryInfo(visibleSets);
      const matches = getReverseMatchItems(visibleSets);
      const { slice, paginationHtml, totalPages } = paginateSessionItems(matches, "photos");
      const refThumbUrl = refInfo.path ? `/api/thumbnail?path=${encodeURIComponent(refInfo.path)}&size=120` : "";
      const resStr = refInfo.resolution ? `${refInfo.resolution[0]}\u00d7${refInfo.resolution[1]}` : "";
      const metaBits = [];
      if (resStr) metaBits.push(`<span>${escapeHtml(resStr)}</span>`);
      if (refInfo.size > 0) metaBits.push(`<span>${escapeHtml(formatBytes(refInfo.size))}</span>`);
      metaBits.push(`<span class="reverse-banner-count">${matches.length.toLocaleString()} similar image${matches.length === 1 ? "" : "s"} found</span>`);

      const bannerHtml = `
        <div class="reverse-query-banner" id="reverse-query-banner">
          <div class="reverse-banner-thumb-wrap">
            ${refThumbUrl ? `<img class="reverse-banner-thumb" src="${refThumbUrl}" alt="${escapeHtml(refInfo.name)}" />` : ""}
          </div>
          <div class="reverse-banner-info">
            <div class="reverse-banner-title-row">
              <span class="reverse-banner-badge">Reference</span>
              <span class="reverse-banner-name" title="${escapeHtml(refInfo.path)}">${escapeHtml(refInfo.name)}</span>
            </div>
            <div class="reverse-banner-sub">${metaBits.join(" &middot; ")}</div>
          </div>
          <button type="button" class="btn btn-secondary btn-xs reverse-banner-btn" id="btn-banner-change-reference" data-change-reference="1">Change Reference</button>
        </div>
      `;

      const cardsHtml = slice.length
        ? `<div class="results-grid">${slice.map(({ meta, dupSet }) => renderGridCardHtml(meta, dupSet, true, false)).join("")}</div>`
        : `<div class="empty-state"><h3>No Similar Images Found</h3><p>Try raising the similarity threshold or choosing a different reference image.</p></div>`;

      el.resultsList.innerHTML = bannerHtml + cardsHtml + paginationHtml;
      bindSessionPaginationEvents(totalPages);
      return;
    }

    if (state.mode === "keywords") {
      const matches = getKeywordMatchItems(visibleSets);
      const { slice, paginationHtml, totalPages } = paginateSessionItems(matches, "photos");
      const bannerHtml = renderKeywordSearchBannerHtml(matches.length);
      const cardsHtml = slice.length
        ? `<div class="results-grid">${slice.map(({ meta, dupSet }) => renderGridCardHtml(meta, dupSet, false, true, false)).join("")}</div>`
        : `<div class="empty-state"><h3>No Matching Photos Found</h3><p>Try switching sensitivity to <strong>Broad</strong> or searching with another keyword above.</p></div>`;

      el.resultsList.innerHTML = bannerHtml + cardsHtml + paginationHtml;
      bindSessionPaginationEvents(totalPages);
      return;
    }

    if (state.mode === "highlights") {
      const highlights = getHighlightItems(visibleSets);
      const { slice, paginationHtml, totalPages } = paginateSessionItems(highlights, "photos");
      const bannerHtml = renderHighlightsBannerHtml(highlights.length);
      const cardsHtml = slice.length
        ? `<div class="results-grid">${slice.map(({ meta, dupSet }) => renderGridCardHtml(meta, dupSet, false, false, true)).join("")}</div>`
        : `<div class="empty-state"><h3>No Highlights Picked</h3><p>Try disabling blink/blurry exclusions or adding more photos to your scan folders.</p></div>`;

      el.resultsList.innerHTML = bannerHtml + cardsHtml + paginationHtml;
      bindSessionPaginationEvents(totalPages);
      return;
    }

    if (state.mode === "all_photos") {
      const allItems = getHighlightItems(visibleSets);
      const { slice, paginationHtml, totalPages } = paginateSessionItems(allItems, "photos");
      const cardsHtml = slice.length
        ? `<div class="results-grid">${slice.map(({ meta, dupSet }) => renderGridCardHtml(meta, dupSet, false, false, false, true)).join("")}</div>`
        : `<div class="empty-state"><h3>No Photos Found</h3><p>Add one or more folders containing images and click Scan Now.</p></div>`;

      el.resultsList.innerHTML = cardsHtml + paginationHtml;
      bindSessionPaginationEvents(totalPages);
      return;
    }

    const { slice: pagedSets, paginationHtml, totalPages } = paginateSessionItems(visibleSets, "sets");
    const baseOffset = state.sessionShowAll ? 0 : (Number(state.sessionGridPage) || 0) * SESSION_GRID_PAGE_SIZE;
    const sectionsHtml = pagedSets
      .map((dupSet, localIdx) => {
        const idx = baseOffset + localIdx;
        const setNum = idx + 1;
        const bestMeta = dupSet.metas.find((m) => m.is_best) || dupSet.metas[dupSet.best_index] || dupSet.metas[0];
        const selectableNonBestPaths = dupSet.metas
          .filter((m) => m.path !== bestMeta?.path && !m.is_protected)
          .map((m) => m.path);
        const allDupesSelected =
          selectableNonBestPaths.length > 0 && selectableNonBestPaths.every((p) => state.selectedPaths.has(p));
        const burstPill = dupSet.is_burst
          ? `<span class="pill pill-burst" title="Burst photo sequence (&le; 3s EXIF)">BURST</span>`
          : "";
        const cards = dupSet.metas.map((meta) => renderGridCardHtml(meta, dupSet, false)).join("");
        return `
          <section class="grid-set-section" data-set-idx="${idx}" data-set-id="${escapeHtml(dupSet.id)}">
            <div class="grid-set-header">
              <div class="set-card-header-left">
                <span class="set-card-title">Set ${setNum}</span>
                ${burstPill}
                <span class="set-card-subtitle">${dupSet.metas.length} files &middot; ${escapeHtml(formatBytes(dupSet.size))} each</span>
              </div>
              <div class="set-card-header-right">
                <button class="btn btn-xs btn-ignore-set" data-ignore-set="${escapeHtml(dupSet.id)}" title="Not a duplicate — hide this set in future scans">Ignore</button>
                <button class="btn btn-xs btn-select-dupes ${allDupesSelected ? "active" : ""}" data-select-dupes="${escapeHtml(dupSet.id)}" ${selectableNonBestPaths.length === 0 ? "disabled" : ""} title="Toggle selection of all unprotected duplicates in this set (keeps BEST)">
                  ${allDupesSelected ? "Deselect Set" : "Select Dupes"}
                </button>
                <span class="savings-badge">Save ${escapeHtml(formatBytes(dupSet.wasted_space))}</span>
              </div>
            </div>
            <div class="results-grid">${cards}</div>
          </section>
        `;
      })
      .join("");

    el.resultsList.innerHTML = sectionsHtml + paginationHtml;
    bindSessionPaginationEvents(totalPages);
  }

  function renderEmptyFolderResults() {
    el.resultsSummaryText.textContent = `${state.emptyFolders.length} empty folder${state.emptyFolders.length === 1 ? "" : "s"}`;
    if (!state.emptyFolders.length) {
      el.resultsList.innerHTML = `
        <div class="empty-state">
          <h3>No Empty Folders Found</h3>
          <p>Your scanned directories contain no empty folders.</p>
        </div>
      `;
      return;
    }

    const headerHtml = `
      <div class="toolbar-row" style="margin-bottom:4px;">
        <div class="toolbar-group">
          <button class="btn btn-secondary btn-sm" id="btn-empty-select-all">Select All</button>
          <button class="btn btn-ghost btn-sm" id="btn-empty-deselect-all">Deselect All</button>
        </div>
        <button class="btn btn-danger btn-sm" id="btn-empty-delete" ${state.selectedEmptyFolders.size ? "" : "disabled"}>
          Delete Selected Folders (${state.selectedEmptyFolders.size})
        </button>
      </div>
    `;

    const rowsHtml = state.emptyFolders
      .map((folder) => {
        const checked = state.selectedEmptyFolders.has(folder);
        return `
          <label class="empty-folder-row">
            <input type="checkbox" class="file-checkbox empty-cb" data-empty-path="${escapeHtml(folder)}" ${checked ? "checked" : ""} />
            <span class="file-name" style="max-width:none;">${escapeHtml(folder)}</span>
          </label>
        `;
      })
      .join("");

    el.resultsList.innerHTML = headerHtml + rowsHtml;

    el.resultsList.querySelector("#btn-empty-select-all")?.addEventListener("click", () => {
      state.emptyFolders.forEach((f) => state.selectedEmptyFolders.add(f));
      renderEmptyFolderResults();
    });
    el.resultsList.querySelector("#btn-empty-deselect-all")?.addEventListener("click", () => {
      state.selectedEmptyFolders.clear();
      renderEmptyFolderResults();
    });
    el.resultsList.querySelector("#btn-empty-delete")?.addEventListener("click", deleteSelectedEmptyFolders);
    el.resultsList.querySelectorAll(".empty-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        const p = cb.dataset.emptyPath;
        if (cb.checked) state.selectedEmptyFolders.add(p);
        else state.selectedEmptyFolders.delete(p);
        renderEmptyFolderResults();
      });
    });
  }

  function renderResults() {
    if (state.mode === "empty") {
      el.resultsList.classList.remove("grid-view-active");
      unmountVirtualContainer();
      updateQuickFilterBar();
      updateResultFilterChips();
      el.btnReviewMode.disabled = true;
      if (el.btnSurveyMode) el.btnSurveyMode.disabled = true;
      renderEmptyFolderResults();
      return;
    }

    updateQuickFilterBar();
    updateResultFilterChips();
    const visibleSets = getVisibleSets();
    el.btnReviewMode.disabled = state.sets.length === 0;
    if (el.btnSurveyMode) {
      el.btnSurveyMode.disabled =
        state.mode === "empty" || state.mode === "audio" || state.mode === "videos" || state.sets.length === 0;
    }
    if (el.btnOpenInLibrary) {
      el.btnOpenInLibrary.disabled = state.folders.length === 0 && state.sets.length === 0;
    }
    const anyFilterActive =
      state.quickFilter !== "all" ||
      state.resultFilter !== "all" ||
      Boolean(state.personFilter) ||
      Boolean(state.gearFilter);
    if (state.mode === "reverse") {
      const matchCount = getReverseMatchItems(visibleSets).length;
      el.resultsSummaryText.textContent = `${matchCount.toLocaleString()} similar image${matchCount === 1 ? "" : "s"}`;
    } else if (state.mode === "keywords") {
      const matchCount = getKeywordMatchItems(visibleSets).length;
      el.resultsSummaryText.textContent = `${matchCount.toLocaleString()} matching photo${matchCount === 1 ? "" : "s"}`;
    } else if (state.mode === "highlights") {
      const matchCount = getHighlightItems(visibleSets).length;
      el.resultsSummaryText.textContent = `${matchCount.toLocaleString()} highlight photo${matchCount === 1 ? "" : "s"}`;
    } else if (state.mode === "all_photos") {
      const matchCount = getHighlightItems(visibleSets).length;
      el.resultsSummaryText.textContent = `${matchCount.toLocaleString()} photo${matchCount === 1 ? "" : "s"}`;
    } else {
      el.resultsSummaryText.textContent = !anyFilterActive
        ? `${state.totalSets.toLocaleString()} set${state.totalSets === 1 ? "" : "s"} · ${formatBytes(state.totalWastedSpace)}`
        : `${visibleSets.length.toLocaleString()} of ${state.totalSets.toLocaleString()} sets · ${formatBytes(state.totalWastedSpace)}`;
    }

    if (!state.sets.length) {
      if (state.mode === "keywords" && (state.keywordSearchInfo || state.keywordQuery)) {
        renderGridResults([]);
        clearInspector();
        return;
      }
      el.resultsList.classList.remove("grid-view-active");
      unmountVirtualContainer();
      if (state.query) {
        el.resultsList.innerHTML = `
          <div class="empty-state">
            <h3>No Matching Sets</h3>
            <p>Try clearing or adjusting your search filter.</p>
          </div>
        `;
      } else {
        el.resultsList.innerHTML = renderQuickStartEmptyHtml();
      }
      clearInspector();
      return;
    }

    if (!visibleSets.length) {
      el.resultsList.classList.remove("grid-view-active");
      unmountVirtualContainer();
      let label = "No Matching Sets";
      let desc = "No duplicate sets match the active filter.";
      if (state.resultFilter === "blinks") {
        label = "No Blink Sets";
        desc = "No photos with closed eyes were detected in the current results.";
      } else if (state.resultFilter === "blurry") {
        label = "No Blurry Sets";
        desc = "No soft or blurry photos were detected in the current results.";
      } else if (state.resultFilter === "smiling") {
        label = "No Smiling Photos";
        desc = "No smiling faces were detected in the current results.";
      } else if (state.resultFilter === "eye_contact") {
        label = "No Eye Contact Photos";
        desc = "No photos with direct eye contact were detected in the current results.";
      } else if (state.resultFilter === "talking") {
        label = "No Talking / Open-Mouth Photos";
        desc = "No open-mouth or talking expressions were detected in the current results.";
      } else if (state.resultFilter === "exposure") {
        label = "No Exposure Issues";
        desc = "No overexposed, underexposed, or backlit photos were detected in the current results.";
      } else if (state.resultFilter === "tilted") {
        label = "No Tilted Horizons";
        desc = "No photos with a noticeably tilted horizon were detected in the current results.";
      } else if (state.resultFilter === "clutter") {
        label = "No Clutter Photos";
        desc = "No screenshots, documents, memes, pocket shots, or motion-blur photos were flagged.";
      } else if (state.resultFilter === "catalog") {
        label = "No Catalog Sets";
        desc = "No sets with rated, edited, picked, or published Lightroom / darktable photos were found.";
      } else if (state.gearFilter) {
        label = "No Matching Gear Photos";
        desc = `No photos matched ${state.gearFilter.kind === "camera" ? "camera" : "lens"} "${escapeHtml(state.gearFilter.value)}".`;
      } else if (state.quickFilter === "selected") {
        label = "No Selected Sets";
        desc = "Select files using checkboxes or Smart Select to review them here before cleanup.";
      } else if (state.quickFilter === "bursts") {
        label = "No Burst Sets";
        desc = "No burst photo sequences were detected in the current results.";
      }
      el.resultsList.innerHTML = `
        <div class="empty-state">
          <h3>${label}</h3>
          <p>${desc}</p>
          <div class="quickstart-actions">
            <button type="button" class="btn btn-secondary btn-sm" data-reset-result-filter="1" data-reset-quick-filter="1">Show All Sets</button>
          </div>
        </div>
      `;
      return;
    }

    if (state.viewMode === "grid") {
      renderGridResults(visibleSets);
      return;
    }

    el.resultsList.classList.remove("grid-view-active");
    rebuildVirtualOffsets();
    mountVirtualContainer();
    renderVirtualWindow(true);
  }

  return {
    getVirtualMetrics,
    rebuildVirtualOffsets,
    mountVirtualContainer,
    unmountVirtualContainer,
    renderSetCardHtml,
    renderVirtualWindow,
    scheduleVirtualRender,
    renderQuickStartEmptyHtml,
    updateEmptyStateActions,
    getReverseQueryInfo,
    getReverseMatchItems,
    getKeywordMatchItems,
    getHighlightItems,
    renderHighlightsBannerHtml,
    renderKeywordSearchBannerHtml,
    renderGridCardHtml,
    renderGridResults,
    renderEmptyFolderResults,
    renderResults,
  };
}
