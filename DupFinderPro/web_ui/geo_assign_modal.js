/**
 * GlassBox Photo v9.16.0 — Interactive GPS Location Assignment & GPX Track-Log Modal
 * 100% Offline Natural Earth Vector Map + Opt-in Same-Origin Street Tiles + Offline City Search + GPX Track Matching.
 * Strict CSP compliant: zero inline event handlers, zero native dialogs, zero external URLs.
 */

function escHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function clamp(v, min, max) {
  return Math.max(min, Math.min(max, v));
}

function lonLatToMercator(lon, lat) {
  const clampedLat = clamp(Number(lat) || 0, -85.0511, 85.0511);
  const latRad = (clampedLat * Math.PI) / 180;
  const x = (Number(lon) + 180) / 360;
  const y = (1 - Math.log(Math.tan(Math.PI / 4 + latRad / 2)) / Math.PI) / 2;
  return [clamp(x, 0, 1), clamp(y, 0, 1)];
}

function mercatorToLonLat(mx, my) {
  const cx = clamp(Number(mx) || 0.5, 0, 1);
  const cy = clamp(Number(my) || 0.5, 0, 1);
  const lon = cx * 360 - 180;
  const n = Math.PI - 2 * Math.PI * cy;
  const lat = (180 / Math.PI) * Math.atan(Math.sinh(n));
  return {
    lat: clamp(lat, -85.0511, 85.0511),
    lon: clamp(lon, -180, 180),
  };
}

function ringToMercatorPath(ring) {
  if (!Array.isArray(ring) || ring.length < 2) return "";
  let d = "";
  for (let i = 0; i < ring.length; i++) {
    const pt = ring[i];
    if (!Array.isArray(pt) || pt.length < 2) continue;
    const [mx, my] = lonLatToMercator(pt[0], pt[1]);
    d += `${i === 0 ? "M" : "L"}${(mx * 1000).toFixed(2)},${(my * 1000).toFixed(2)}`;
  }
  return d ? `${d}Z` : "";
}

function geojsonToSvgPaths(geojson) {
  const features = Array.isArray(geojson?.features) ? geojson.features : [];
  const paths = [];
  for (const feat of features) {
    const geom = feat?.geometry;
    if (!geom || !geom.coordinates) continue;
    if (geom.type === "Polygon") {
      const segs = geom.coordinates.map(ringToMercatorPath).filter(Boolean).join(" ");
      if (segs) paths.push(segs);
    } else if (geom.type === "MultiPolygon") {
      const segs = [];
      for (const poly of geom.coordinates) {
        if (!Array.isArray(poly)) continue;
        for (const ring of poly) {
          const p = ringToMercatorPath(ring);
          if (p) segs.push(p);
        }
      }
      if (segs.length) paths.push(segs.join(" "));
    }
  }
  return paths;
}

const FALLBACK_CONTINENTS_LONLAT = [
  [[-166, 60], [-145, 70], [-115, 70], [-82, 65], [-60, 48], [-74, 34], [-82, 25], [-96, 18], [-82, 8], [-90, 14], [-108, 22], [-122, 37], [-134, 56]],
  [[-55, 78], [-35, 82], [-20, 72], [-42, 60], [-56, 68]],
  [[-80, 10], [-62, 10], [-36, -6], [-40, -22], [-58, -38], [-68, -54], [-74, -46], [-72, -20], [-81, -4]],
  [[-10, 36], [-6, 44], [2, 51], [8, 58], [18, 69], [32, 70], [40, 62], [32, 46], [24, 38], [14, 41], [4, 43]],
  [[-17, 15], [-6, 35], [12, 37], [32, 31], [43, 12], [51, 11], [40, -12], [32, -26], [20, -34], [12, -16], [8, 4], [-8, 5]],
  [[36, 42], [44, 62], [75, 72], [120, 72], [166, 66], [150, 52], [134, 42], [122, 30], [108, 16], [100, 14], [90, 22], [78, 8], [68, 24], [56, 26], [42, 32]],
  [[130, 31], [140, 35], [145, 44], [139, 41], [132, 34]],
  [[114, -22], [132, -12], [148, -18], [153, -28], [146, -38], [132, -32], [116, -34]],
  [[167, -46], [174, -36], [178, -38], [172, -45]],
];

const FALLBACK_MERCATOR_PATHS = FALLBACK_CONTINENTS_LONLAT.map(ringToMercatorPath).filter(Boolean);

function buildMercatorGraticuleHtml() {
  const lines = [];
  for (let lon = -150; lon <= 150; lon += 30) {
    const [mx] = lonLatToMercator(lon, 0);
    const x = (mx * 1000).toFixed(1);
    lines.push(`<line class="map-graticule" x1="${x}" y1="0" x2="${x}" y2="1000" />`);
  }
  for (let lat = -60; lat <= 60; lat += 30) {
    const [, my] = lonLatToMercator(0, lat);
    const y = (my * 1000).toFixed(1);
    lines.push(`<line class="map-graticule" x1="0" y1="${y}" x2="1000" y2="${y}" />`);
  }
  return lines.join("");
}

function buildOsmAttributionBadge() {
  const badge = document.createElement("div");
  badge.className = "map-osm-attribution";
  badge.style.position = "absolute";
  badge.style.right = "8px";
  badge.style.bottom = "6px";
  badge.style.zIndex = "15";
  badge.style.padding = "2px 6px";
  badge.style.borderRadius = "4px";
  badge.style.background = "rgba(15, 23, 42, 0.72)";
  badge.style.color = "rgba(241, 245, 249, 0.88)";
  badge.style.fontSize = "10.5px";
  badge.style.lineHeight = "1.3";
  badge.style.pointerEvents = "auto";
  badge.style.userSelect = "none";
  badge.style.backdropFilter = "blur(4px)";

  const link = document.createElement("a");
  link.href = "https://www.openstreetmap.org/copyright";
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  link.textContent = "© OpenStreetMap contributors";
  link.style.color = "inherit";
  link.style.textDecoration = "none";
  badge.appendChild(link);
  return badge;
}

const DEFAULT_ZOOM = 1.8;
const DEFAULT_CENTER_X = 0.5;
const DEFAULT_CENTER_Y = 0.42;
const MIN_ZOOM = 1.2;
const MAX_ZOOM = 16;

export function createGeoAssignModalController({ apiFetch, showToast, onGpsSaved } = {}) {
  const toast = typeof showToast === "function" ? showToast : () => {};

  const modalEl = document.getElementById("geo-assign-modal");
  const countPillEl = document.getElementById("geo-assign-count-pill");
  const btnClose = document.getElementById("btn-geo-assign-close");
  const btnTabPin = document.getElementById("btn-geo-tab-pin");
  const btnTabGpx = document.getElementById("btn-geo-tab-gpx");
  const searchWrapEl = modalEl?.querySelector(".geo-assign-search-wrap");
  const footerEl = modalEl?.querySelector(".geo-assign-footer");
  const searchInputEl = document.getElementById("geo-assign-search-input");
  const searchResultsEl = document.getElementById("geo-assign-search-results");
  const btnZoomIn = document.getElementById("btn-geo-assign-zoom-in");
  const btnZoomOut = document.getElementById("btn-geo-assign-zoom-out");
  const btnReset = document.getElementById("btn-geo-assign-reset");
  const zoomLabelEl = document.getElementById("geo-assign-zoom-label");
  const viewportEl = document.getElementById("geo-assign-map-viewport");
  const latInputEl = document.getElementById("geo-assign-lat");
  const lonInputEl = document.getElementById("geo-assign-lon");
  const placeLabelEl = document.getElementById("geo-assign-place-label");
  const btnClear = document.getElementById("btn-geo-assign-clear");
  const btnCancel = document.getElementById("btn-geo-assign-cancel");
  const btnSave = document.getElementById("btn-geo-assign-save");

  const gpxPanelEl = document.getElementById("geo-assign-gpx-panel");
  const gpxFileInputEl = document.getElementById("geo-gpx-file-input");
  const btnGpxChoose = document.getElementById("btn-geo-gpx-choose");
  const gpxTrackInfoEl = document.getElementById("geo-gpx-track-info");
  const gpxTzOffsetEl = document.getElementById("geo-gpx-tz-offset");
  const gpxDriftSecEl = document.getElementById("geo-gpx-drift-sec");
  const gpxMaxGapEl = document.getElementById("geo-gpx-max-gap");
  const gpxSummaryEl = document.getElementById("geo-gpx-summary");
  const btnGpxApply = document.getElementById("btn-geo-gpx-apply");

  let targetPaths = [];
  let previousFocusEl = null;
  let busy = false;
  let activeTab = "pin";

  let zoom = DEFAULT_ZOOM;
  let centerX = DEFAULT_CENTER_X;
  let centerY = DEFAULT_CENTER_Y;
  let selectedLat = null;
  let selectedLon = null;
  let currentPlaceLabel = "";

  let gpxXmlText = "";
  let gpxXmlList = [];
  let gpxFileName = "";
  let gpxPreviewData = null;
  let gpxPreviewTimer = null;
  let gpxPreviewSeq = 0;
  let gpxLoading = false;
  let gpxMatchDots = [];

  let onlineTiles = false;
  let tileStyle = "dark";
  let geojsonPaths = null;
  let geojsonLoaded = false;

  let dragging = false;
  let dragMoved = false;
  let dragStartClientX = 0;
  let dragStartClientY = 0;
  let dragStartCenterX = DEFAULT_CENTER_X;
  let dragStartCenterY = DEFAULT_CENTER_Y;

  let searchDebounceTimer = null;
  let searchSeq = 0;
  let searchResults = [];
  let activeSearchIndex = -1;

  let reverseDebounceTimer = null;
  let reverseSeq = 0;
  let manualInputDebounceTimer = null;

  let pinEl = null;
  let svgEl = null;
  let tilesLayerEl = null;
  let gpxOverlaySvgEl = null;
  let gpxMarkersLayerEl = null;
  let mapHintEl = null;

  function isOpen() {
    return Boolean(modalEl && !modalEl.classList.contains("hidden"));
  }

  function hasGpxApplicableMatches() {
    const matched = Number(gpxPreviewData?.matched_count ?? 0);
    const preserved = Number(gpxPreviewData?.preserved_existing_gps ?? 0);
    return (gpxXmlList.length > 0 || Boolean(gpxXmlText)) && (matched > 0 || preserved > 0);
  }

  function setBusy(nextBusy) {
    busy = Boolean(nextBusy);
    if (btnSave) {
      btnSave.disabled = busy || !hasValidCoords();
      btnSave.textContent = busy ? "Saving…" : "Save GPS to XMP";
    }
    if (btnClear) btnClear.disabled = busy || targetPaths.length === 0;
    if (btnCancel) btnCancel.disabled = busy;
    if (btnClose) btnClose.disabled = busy;
    if (btnGpxApply) {
      btnGpxApply.disabled = busy || gpxLoading || !hasGpxApplicableMatches();
      btnGpxApply.textContent = busy && activeTab === "gpx" ? "Applying…" : "Apply GPX to XMP";
    }
    if (btnGpxChoose) btnGpxChoose.disabled = busy || gpxLoading;
  }

  function hasValidCoords() {
    return (
      typeof selectedLat === "number" &&
      typeof selectedLon === "number" &&
      Number.isFinite(selectedLat) &&
      Number.isFinite(selectedLon) &&
      selectedLat >= -90 &&
      selectedLat <= 90 &&
      selectedLon >= -180 &&
      selectedLon <= 180
    );
  }

  function syncButtons() {
    if (btnSave) btnSave.disabled = busy || !hasValidCoords();
    if (btnClear) btnClear.disabled = busy || targetPaths.length === 0;
    if (btnGpxApply) {
      btnGpxApply.disabled = busy || gpxLoading || !hasGpxApplicableMatches();
    }
    if (btnGpxChoose) btnGpxChoose.disabled = busy || gpxLoading;
  }

  function formatTzLabel(offsetMin) {
    const sign = offsetMin >= 0 ? "+" : "-";
    const abs = Math.abs(offsetMin);
    const hh = String(Math.floor(abs / 60)).padStart(2, "0");
    const mm = String(abs % 60).padStart(2, "0");
    return `UTC${sign}${hh}:${mm}`;
  }

  function initDefaultGpxControls() {
    const localOffsetMin = -new Date().getTimezoneOffset();
    if (gpxTzOffsetEl) {
      const targetVal = String(localOffsetMin);
      const hasOption = Array.from(gpxTzOffsetEl.options).some((opt) => opt.value === targetVal);
      if (!hasOption) {
        const opt = document.createElement("option");
        opt.value = targetVal;
        opt.textContent = `${formatTzLabel(localOffsetMin)} (Local)`;
        gpxTzOffsetEl.appendChild(opt);
      }
      gpxTzOffsetEl.value = targetVal;
    }
    if (gpxDriftSecEl) gpxDriftSecEl.value = "0";
    if (gpxMaxGapEl) gpxMaxGapEl.value = "1800";
  }

  function getGpxTzOffsetMin() {
    const val = Number(gpxTzOffsetEl?.value ?? 0);
    return Number.isFinite(val) ? Math.round(val) : 0;
  }

  function getGpxDriftSec() {
    const val = Number(gpxDriftSecEl?.value ?? 0);
    return Number.isFinite(val) ? Math.round(val) : 0;
  }

  function getGpxMaxGapSec() {
    const val = Number(gpxMaxGapEl?.value ?? 1800);
    return Number.isFinite(val) && val > 0 ? Math.round(val) : 1800;
  }

  function resetGpxState() {
    clearTimeout(gpxPreviewTimer);
    gpxPreviewSeq++;
    gpxXmlText = "";
    gpxXmlList = [];
    gpxFileName = "";
    gpxPreviewData = null;
    gpxLoading = false;
    gpxMatchDots = [];
    if (gpxFileInputEl) gpxFileInputEl.value = "";
    if (gpxTrackInfoEl) {
      gpxTrackInfoEl.textContent = "Drop .gpx file(s) here or click Load .gpx Track(s)…";
      gpxTrackInfoEl.classList.add("is-muted");
    }
    if (gpxSummaryEl) gpxSummaryEl.innerHTML = "";
    gpxPanelEl?.classList.remove("is-dragover");
    renderGpxOverlay();
    syncButtons();
  }

  function updateMapHint() {
    if (!mapHintEl) return;
    mapHintEl.textContent =
      activeTab === "gpx"
        ? "Drag to pan · Scroll to zoom · Hover dots for photo matches"
        : "Click map to drop GPS pin · Drag to pan · Scroll to zoom";
  }

  function setActiveTab(tab) {
    activeTab = tab === "gpx" ? "gpx" : "pin";
    const isGpx = activeTab === "gpx";

    btnTabPin?.classList.toggle("active", !isGpx);
    btnTabPin?.setAttribute("aria-selected", String(!isGpx));
    btnTabGpx?.classList.toggle("active", isGpx);
    btnTabGpx?.setAttribute("aria-selected", String(isGpx));

    gpxPanelEl?.classList.toggle("hidden", !isGpx);
    searchWrapEl?.classList.toggle("hidden", isGpx);
    footerEl?.classList.toggle("hidden", isGpx);
    viewportEl?.classList.toggle("is-gpx-mode", isGpx);

    if (isGpx) {
      hideSearchDropdown();
    }
    updateMapHint();
    renderGpxOverlay();
    updateViewport();
    syncButtons();
  }

  function setPlaceLabel(text, isMuted = false) {
    currentPlaceLabel = isMuted ? "" : String(text || "");
    if (!placeLabelEl) return;
    placeLabelEl.textContent = String(text || "");
    placeLabelEl.classList.toggle("is-muted", Boolean(isMuted));
  }

  function syncCoordInputs() {
    if (latInputEl) {
      latInputEl.value = hasValidCoords() ? selectedLat.toFixed(6) : "";
    }
    if (lonInputEl) {
      lonInputEl.value = hasValidCoords() ? selectedLon.toFixed(6) : "";
    }
  }

  function hideSearchDropdown() {
    if (searchResultsEl) {
      searchResultsEl.classList.add("hidden");
      searchResultsEl.innerHTML = "";
    }
    searchResults = [];
    activeSearchIndex = -1;
  }

  async function ensureMapConfig() {
    if (!apiFetch) return;
    try {
      const settings = await apiFetch("/api/settings");
      const s = settings?.settings && typeof settings.settings === "object" ? settings.settings : settings;
      if (s && typeof s.map_online_tiles === "boolean") {
        onlineTiles = s.map_online_tiles;
      }
      if (s && typeof s.map_tile_style === "string" && s.map_tile_style) {
        tileStyle = s.map_tile_style;
      }
    } catch {
      // Keep defaults (offline vector map)
    }

    if (!onlineTiles && !geojsonLoaded) {
      geojsonLoaded = true;
      for (const endpoint of ["/api/map/offline-geojson", "/api/map/geojson"]) {
        try {
          const data = await apiFetch(endpoint);
          if (Array.isArray(data?.features) && data.features.length > 0) {
            geojsonPaths = geojsonToSvgPaths(data);
            break;
          }
        } catch {
          // Try next endpoint or fall back to built-in continents
        }
      }
    }
  }

  function renderMapStage() {
    if (!viewportEl) return;
    const activePaths =
      Array.isArray(geojsonPaths) && geojsonPaths.length > 0
        ? geojsonPaths
        : FALLBACK_MERCATOR_PATHS;

    const baseLayerHtml = onlineTiles
      ? `<div class="map-tiles-layer style-${escHtml(tileStyle || "dark")}" aria-hidden="true"></div>`
      : `
        <svg class="geo-assign-map-svg" viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label="Interactive World Map">
          <rect class="map-ocean" x="-2000" y="-2000" width="5000" height="5000" />
          ${buildMercatorGraticuleHtml()}
          ${activePaths.map((d) => `<path class="map-land" d="${d}" />`).join("")}
        </svg>
      `;

    viewportEl.innerHTML = `
      ${baseLayerHtml}
      <svg class="geo-gpx-overlay-svg hidden" id="geo-gpx-overlay-svg" viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-hidden="true"></svg>
      <div class="geo-gpx-markers-layer hidden" id="geo-gpx-markers-layer"></div>
      <div class="geo-assign-pin hidden" id="geo-assign-pin" aria-hidden="true">
        <span class="geo-assign-pin-pulse"></span>
        <span class="geo-assign-pin-head"></span>
        <span class="geo-assign-pin-tip"></span>
      </div>
      <div class="geo-assign-map-hint" aria-hidden="true">Click map to drop GPS pin &middot; Drag to pan &middot; Scroll to zoom</div>
    `;

    svgEl = viewportEl.querySelector(".geo-assign-map-svg");
    tilesLayerEl = viewportEl.querySelector(".map-tiles-layer");
    gpxOverlaySvgEl = viewportEl.querySelector("#geo-gpx-overlay-svg");
    gpxMarkersLayerEl = viewportEl.querySelector("#geo-gpx-markers-layer");
    pinEl = viewportEl.querySelector("#geo-assign-pin");
    mapHintEl = viewportEl.querySelector(".geo-assign-map-hint");
    if (onlineTiles === true) {
      viewportEl.appendChild(buildOsmAttributionBadge());
    }
    updateMapHint();
    renderGpxOverlay();
    updateViewport();
  }

  function renderGpxOverlay() {
    gpxMatchDots = [];
    const showGpx = activeTab === "gpx" && Boolean(gpxPreviewData);

    if (gpxOverlaySvgEl) {
      gpxOverlaySvgEl.classList.toggle("hidden", !showGpx);
      if (!showGpx) {
        gpxOverlaySvgEl.innerHTML = "";
      } else {
        const rawPolyline = Array.isArray(gpxPreviewData?.polyline) ? gpxPreviewData.polyline : [];
        const pts = [];
        for (const pair of rawPolyline) {
          if (!Array.isArray(pair) || pair.length < 2) continue;
          const lat = Number(pair[0]);
          const lon = Number(pair[1]);
          if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
          const [mx, my] = lonLatToMercator(lon, lat);
          pts.push(`${(mx * 1000).toFixed(5)},${(my * 1000).toFixed(5)}`);
        }
        gpxOverlaySvgEl.innerHTML =
          pts.length >= 2
            ? `<polyline class="geo-gpx-polyline" points="${pts.join(" ")}" vector-effect="non-scaling-stroke" />`
            : "";
      }
    }

    if (gpxMarkersLayerEl) {
      gpxMarkersLayerEl.classList.toggle("hidden", !showGpx);
      gpxMarkersLayerEl.innerHTML = "";
      if (showGpx) {
        const matches = Array.isArray(gpxPreviewData?.matches) ? gpxPreviewData.matches : [];
        const frag = document.createDocumentFragment();
        for (const m of matches) {
          const lat = Number(m?.lat);
          const lon = Number(m?.lon);
          if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
          const status = String(m?.status || "").toLowerCase();
          const isPreserved =
            status === "preserved_exif" ||
            status === "preserved_existing_gps" ||
            status === "preserved";
          const [mx, my] = lonLatToMercator(lon, lat);

          const dot = document.createElement("div");
          dot.className = isPreserved ? "geo-gpx-match-dot is-preserved" : "geo-gpx-match-dot";
          const name = String(m?.name || m?.path || "Photo").trim();
          const place = String(m?.place || "").trim() || `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
          const eleNum = m?.ele != null ? Number(m.ele) : NaN;
          const elePart = Number.isFinite(eleNum) ? ` · ${Math.round(eleNum).toLocaleString()} m` : "";
          const delta = Number(m?.delta_sec);
          const detail = isPreserved
            ? "Existing EXIF GPS preserved"
            : Number.isFinite(delta)
              ? `Matched (Δ ${Math.round(Math.abs(delta))}s)`
              : "Matched";
          dot.title = `${name} — ${place}${elePart} (${detail})`;
          if (isPreserved) {
            dot.textContent = "🔒";
          }
          frag.appendChild(dot);
          gpxMatchDots.push({ el: dot, mx, my });
        }
        gpxMarkersLayerEl.appendChild(frag);
      }
    }
  }

  function fitMapToGpxTrack(polyline, matches) {
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    let count = 0;

    const addLatLon = (lat, lon) => {
      const nLat = Number(lat);
      const nLon = Number(lon);
      if (!Number.isFinite(nLat) || !Number.isFinite(nLon)) return;
      const [mx, my] = lonLatToMercator(nLon, nLat);
      if (mx < minX) minX = mx;
      if (mx > maxX) maxX = mx;
      if (my < minY) minY = my;
      if (my > maxY) maxY = my;
      count++;
    };

    if (Array.isArray(polyline)) {
      for (const pt of polyline) {
        if (Array.isArray(pt) && pt.length >= 2) {
          addLatLon(pt[0], pt[1]);
        }
      }
    }
    if (Array.isArray(matches)) {
      for (const m of matches) {
        if (m && m.lat != null && m.lon != null) {
          addLatLon(m.lat, m.lon);
        }
      }
    }

    if (count === 0) return;

    centerX = clamp((minX + maxX) / 2, 0.02, 0.98);
    centerY = clamp((minY + maxY) / 2, 0.04, 0.96);

    const spanX = maxX - minX;
    const spanY = maxY - minY;
    const rect = viewportEl?.getBoundingClientRect();
    const stageW = rect?.width || 720;
    const stageH = rect?.height || 360;

    if (spanX < 1e-6 && spanY < 1e-6) {
      zoom = 12;
    } else {
      const worldPxX = spanX > 1e-6 ? (stageW * 0.78) / spanX : Infinity;
      const worldPxY = spanY > 1e-6 ? (stageH * 0.78) / spanY : Infinity;
      const targetWorldPx = Math.min(worldPxX, worldPxY);
      const targetZoom = Math.log2(Math.max(1, targetWorldPx) / 256);
      zoom = clamp(targetZoom, MIN_ZOOM, MAX_ZOOM);
    }
    updateViewport();
  }

  function updateViewport() {
    if (!viewportEl) return;
    const rect = viewportEl.getBoundingClientRect();
    const stageW = rect.width || 720;
    const stageH = rect.height || 360;
    const worldPx = 256 * Math.pow(2, zoom);

    if (zoomLabelEl) {
      zoomLabelEl.textContent = `Z${zoom.toFixed(1)}`;
    }

    // 1. Offline vector SVG viewBox + GPX overlay SVG viewBox
    const vw = (stageW / worldPx) * 1000;
    const vh = (stageH / worldPx) * 1000;
    const vx = centerX * 1000 - vw / 2;
    const vy = centerY * 1000 - vh / 2;
    const viewBoxStr = `${vx.toFixed(4)} ${vy.toFixed(4)} ${vw.toFixed(4)} ${vh.toFixed(4)}`;

    if (svgEl && !onlineTiles) {
      svgEl.setAttribute("viewBox", viewBoxStr);
    }
    if (gpxOverlaySvgEl && activeTab === "gpx" && gpxPreviewData) {
      gpxOverlaySvgEl.setAttribute("viewBox", viewBoxStr);
    }

    // 2. Same-origin street tiles (when enabled in settings)
    if (tilesLayerEl && onlineTiles) {
      const tz = clamp(Math.round(zoom), 1, 16);
      const numTiles = Math.pow(2, tz);
      const tilePx = worldPx / numTiles;
      const originX = stageW / 2 - centerX * worldPx;
      const originY = stageH / 2 - centerY * worldPx;

      const txMin = Math.floor(-originX / tilePx) - 1;
      const txMax = Math.ceil((stageW - originX) / tilePx);
      const tyMin = Math.max(0, Math.floor(-originY / tilePx) - 1);
      const tyMax = Math.min(numTiles - 1, Math.ceil((stageH - originY) / tilePx));

      const wantedKeys = new Set();
      const existingByKey = new Map();
      tilesLayerEl.querySelectorAll("img.map-tile-img").forEach((img) => {
        existingByKey.set(img.dataset.tileKey, img);
      });

      const frag = document.createDocumentFragment();
      const sizeCss = `${Math.ceil(tilePx) + 1}px`;
      const styleSeg = encodeURIComponent(tileStyle || "osm");
      for (let ty = tyMin; ty <= tyMax; ty++) {
        for (let tx = txMin; tx <= txMax; tx++) {
          const txWrapped = ((tx % numTiles) + numTiles) % numTiles;
          const key = `${styleSeg}/${tz}/${txWrapped}/${ty}/${tx}`;
          wantedKeys.add(key);
          const leftPx = Math.round(originX + tx * tilePx);
          const topPx = Math.round(originY + ty * tilePx);
          let img = existingByKey.get(key);
          if (!img) {
            img = document.createElement("img");
            img.className = "map-tile-img";
            img.dataset.tileKey = key;
            img.alt = "";
            img.draggable = false;
            img.decoding = "async";
            img.src = `/api/map/tile/osm/${tz}/${txWrapped}/${ty}?v=2`;
            img.addEventListener("error", () => {
              img.style.opacity = "0";
            });
            frag.appendChild(img);
          }
          img.style.left = `${leftPx}px`;
          img.style.top = `${topPx}px`;
          img.style.width = sizeCss;
          img.style.height = sizeCss;
        }
      }
      for (const [key, img] of existingByKey.entries()) {
        if (!wantedKeys.has(key)) img.remove();
      }
      tilesLayerEl.appendChild(frag);
    }

    // 3. Position GPS Pin (Pin mode only)
    if (pinEl) {
      if (activeTab !== "pin" || !hasValidCoords()) {
        pinEl.classList.add("hidden");
      } else {
        const [mx, my] = lonLatToMercator(selectedLon, selectedLat);
        const px = (mx - centerX) * worldPx + stageW / 2;
        const py = (my - centerY) * worldPx + stageH / 2;
        const visible = px >= -30 && px <= stageW + 30 && py >= -40 && py <= stageH + 40;
        pinEl.classList.toggle("hidden", !visible);
        if (visible) {
          pinEl.style.left = `${px.toFixed(1)}px`;
          pinEl.style.top = `${py.toFixed(1)}px`;
        }
      }
    }

    // 4. Position GPX Match Dots (GPX mode only)
    if (activeTab === "gpx" && gpxMatchDots.length > 0) {
      for (const item of gpxMatchDots) {
        const px = (item.mx - centerX) * worldPx + stageW / 2;
        const py = (item.my - centerY) * worldPx + stageH / 2;
        const visible = px >= -24 && px <= stageW + 24 && py >= -24 && py <= stageH + 24;
        item.el.classList.toggle("hidden", !visible);
        if (visible) {
          item.el.style.left = `${px.toFixed(1)}px`;
          item.el.style.top = `${py.toFixed(1)}px`;
        }
      }
    }
  }

  function animatePinDrop() {
    if (!pinEl) return;
    pinEl.classList.remove("is-dropping");
    void pinEl.offsetWidth;
    pinEl.classList.add("is-dropping");
  }

  function zoomDelta(delta, anchorClientX = null, anchorClientY = null) {
    const prevZoom = zoom;
    const nextZoom = clamp(prevZoom + delta, MIN_ZOOM, MAX_ZOOM);
    if (Math.abs(nextZoom - prevZoom) < 0.001) return;

    const rect = viewportEl?.getBoundingClientRect();
    if (rect && anchorClientX !== null && anchorClientY !== null && rect.width > 0 && rect.height > 0) {
      const prevWorldPx = 256 * Math.pow(2, prevZoom);
      const nextWorldPx = 256 * Math.pow(2, nextZoom);
      const offX = anchorClientX - rect.left - rect.width / 2;
      const offY = anchorClientY - rect.top - rect.height / 2;
      const anchorMercX = centerX + offX / prevWorldPx;
      const anchorMercY = centerY + offY / prevWorldPx;
      zoom = nextZoom;
      centerX = clamp(anchorMercX - offX / nextWorldPx, 0.02, 0.98);
      centerY = clamp(anchorMercY - offY / nextWorldPx, 0.04, 0.96);
    } else {
      zoom = nextZoom;
    }
    updateViewport();
  }

  function resetView() {
    if (activeTab === "gpx" && gpxPreviewData) {
      fitMapToGpxTrack(gpxPreviewData.polyline, gpxPreviewData.matches);
      return;
    }
    zoom = DEFAULT_ZOOM;
    centerX = DEFAULT_CENTER_X;
    centerY = DEFAULT_CENTER_Y;
    updateViewport();
  }

  function panToLatLon(lat, lon, targetZoom = null) {
    const [mx, my] = lonLatToMercator(lon, lat);
    centerX = clamp(mx, 0.02, 0.98);
    centerY = clamp(my, 0.04, 0.96);
    if (typeof targetZoom === "number" && Number.isFinite(targetZoom)) {
      zoom = clamp(targetZoom, MIN_ZOOM, MAX_ZOOM);
    }
    updateViewport();
  }

  async function runReverseLookup(lat, lon) {
    if (!apiFetch || !Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const seq = ++reverseSeq;
    setPlaceLabel("Looking up nearest city…", true);
    try {
      const params = new URLSearchParams({
        lat: lat.toFixed(6),
        lon: lon.toFixed(6),
      });
      const res = await apiFetch(`/api/geo/reverse?${params.toString()}`);
      if (seq !== reverseSeq || !isOpen()) return;
      const label =
        String(res?.label || "").trim() ||
        [res?.city, res?.country].filter(Boolean).join(", ") ||
        `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
      setPlaceLabel(label, false);
    } catch {
      if (seq !== reverseSeq || !isOpen()) return;
      setPlaceLabel(`${lat.toFixed(4)}, ${lon.toFixed(4)}`, false);
    }
  }

  function scheduleReverseLookup(lat, lon, delayMs = 80) {
    clearTimeout(reverseDebounceTimer);
    reverseDebounceTimer = setTimeout(() => {
      runReverseLookup(lat, lon);
    }, delayMs);
  }

  function setCoordinates(lat, lon, { updateInputs = true, reverse = true, label = null, panZoom = null, dropAnim = true } = {}) {
    selectedLat = clamp(Number(lat), -90, 90);
    selectedLon = clamp(Number(lon), -180, 180);
    if (updateInputs) syncCoordInputs();
    if (panZoom !== null) {
      panToLatLon(selectedLat, selectedLon, panZoom);
    } else {
      updateViewport();
    }
    if (dropAnim) animatePinDrop();
    syncButtons();
    if (label) {
      setPlaceLabel(label, false);
    } else if (reverse) {
      scheduleReverseLookup(selectedLat, selectedLon, 60);
    }
  }

  function selectSearchResult(item) {
    if (!item) return;
    const lat = Number(item.lat);
    const lon = Number(item.lon);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const label = String(item.label || [item.city, item.country].filter(Boolean).join(", ") || "").trim();
    hideSearchDropdown();
    if (searchInputEl) searchInputEl.value = label;
    setCoordinates(lat, lon, {
      updateInputs: true,
      reverse: !label,
      label: label || null,
      panZoom: 9,
      dropAnim: true,
    });
  }

  function renderSearchResults() {
    if (!searchResultsEl) return;
    if (!searchResults.length) {
      searchResultsEl.classList.add("hidden");
      searchResultsEl.innerHTML = "";
      return;
    }
    searchResultsEl.innerHTML = searchResults
      .map((r, idx) => {
        const label = String(r.label || [r.city, r.country].filter(Boolean).join(", ") || "");
        const coords = `${Number(r.lat).toFixed(3)}, ${Number(r.lon).toFixed(3)}`;
        const activeClass = idx === activeSearchIndex ? " is-active" : "";
        return `
          <button type="button" class="geo-assign-search-item${activeClass}" role="option" data-geo-idx="${idx}" aria-selected="${idx === activeSearchIndex ? "true" : "false"}">
            <span class="geo-assign-search-name">${escHtml(label)}</span>
            <span class="geo-assign-search-coords">${escHtml(coords)}</span>
          </button>
        `;
      })
      .join("");
    searchResultsEl.classList.remove("hidden");
  }

  async function runCitySearch(query) {
    const q = String(query || "").trim();
    if (!q || !apiFetch) {
      hideSearchDropdown();
      return;
    }
    const seq = ++searchSeq;
    try {
      const params = new URLSearchParams({ q, limit: "8" });
      const res = await apiFetch(`/api/geo/search?${params.toString()}`);
      if (seq !== searchSeq || !isOpen()) return;
      searchResults = Array.isArray(res?.results) ? res.results : [];
      activeSearchIndex = searchResults.length > 0 ? 0 : -1;
      renderSearchResults();
    } catch {
      if (seq !== searchSeq) return;
      hideSearchDropdown();
    }
  }

  function handleManualCoordInput() {
    clearTimeout(manualInputDebounceTimer);
    const rawLat = String(latInputEl?.value ?? "").trim();
    const rawLon = String(lonInputEl?.value ?? "").trim();
    if (!rawLat || !rawLon) {
      selectedLat = null;
      selectedLon = null;
      updateViewport();
      syncButtons();
      setPlaceLabel("Click anywhere on the map or search a city", true);
      return;
    }
    const lat = Number(rawLat);
    const lon = Number(rawLon);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || lat < -90 || lat > 90 || lon < -180 || lon > 180) {
      selectedLat = null;
      selectedLon = null;
      updateViewport();
      syncButtons();
      return;
    }
    selectedLat = lat;
    selectedLon = lon;
    const nextZoom = zoom < 5 ? 6 : zoom;
    panToLatLon(lat, lon, nextZoom);
    syncButtons();
    manualInputDebounceTimer = setTimeout(() => {
      runReverseLookup(lat, lon);
    }, 250);
  }

  function renderGpxSummary(res) {
    if (!gpxSummaryEl) return;
    if (!res) {
      gpxSummaryEl.innerHTML = "";
      return;
    }
    const matched = Number(res.matched_count ?? 0);
    const preserved = Number(res.preserved_existing_gps ?? 0);
    const unmatched = Number(res.unmatched_count ?? 0);
    const badges = [
      `<span class="geo-gpx-badge is-matched" title="Photos matched to GPX trackpoints">✓ ${matched} matched</span>`,
    ];
    if (preserved > 0) {
      badges.push(
        `<span class="geo-gpx-badge is-preserved" title="Existing embedded EXIF GPS preserved and synced to .xmp">🔒 ${preserved} EXIF preserved</span>`
      );
    }
    badges.push(
      `<span class="geo-gpx-badge is-unmatched" title="Photos outside track time range or max gap">○ ${unmatched} unmatched</span>`
    );
    gpxSummaryEl.innerHTML = badges.join("");
  }

  async function runGpxPreview({ fitBounds = false } = {}) {
    if (!apiFetch || (gpxXmlList.length === 0 && !gpxXmlText) || targetPaths.length === 0) return;
    const seq = ++gpxPreviewSeq;
    gpxLoading = true;
    syncButtons();
    if (gpxSummaryEl) {
      gpxSummaryEl.innerHTML = `<span class="geo-gpx-badge is-unmatched">Matching trackpoints…</span>`;
    }
    try {
      const res = await apiFetch("/api/geo/gpx/preview", {
        method: "POST",
        body: {
          paths: targetPaths,
          gpx_xml: gpxXmlList[0] || gpxXmlText,
          gpx_xmls: gpxXmlList.length > 0 ? gpxXmlList : undefined,
          timezone_offset_min: getGpxTzOffsetMin(),
          clock_drift_sec: getGpxDriftSec(),
          max_gap_sec: getGpxMaxGapSec(),
        },
      });
      if (seq !== gpxPreviewSeq || !isOpen()) return;
      gpxPreviewData = res;
      const trackName = String(res?.track_name || gpxFileName || "GPX Track").trim();
      const ptCount = Number(res?.trackpoint_count ?? 0);
      const trackCount = Number(res?.track_count ?? gpxXmlList.length ?? 1);
      if (gpxTrackInfoEl) {
        const prefix = trackCount > 1 ? `${trackCount} tracks · ` : "";
        gpxTrackInfoEl.textContent = `${prefix}${trackName} (${ptCount.toLocaleString()} pts)`;
        gpxTrackInfoEl.classList.remove("is-muted");
      }
      renderGpxSummary(res);
      renderGpxOverlay();
      if (fitBounds) {
        fitMapToGpxTrack(res?.polyline, res?.matches);
      } else {
        updateViewport();
      }
    } catch (err) {
      if (seq !== gpxPreviewSeq) return;
      gpxPreviewData = null;
      renderGpxOverlay();
      if (gpxSummaryEl) {
        gpxSummaryEl.innerHTML = `<span class="geo-gpx-badge is-error">${escHtml(err?.message || "Failed to parse GPX")}</span>`;
      }
      toast(`GPX preview failed: ${err?.message || "Unknown error"}`, "error");
    } finally {
      if (seq === gpxPreviewSeq) {
        gpxLoading = false;
        syncButtons();
      }
    }
  }

  function scheduleGpxPreview() {
    if (gpxXmlList.length === 0 && !gpxXmlText) return;
    clearTimeout(gpxPreviewTimer);
    gpxPreviewTimer = setTimeout(() => {
      runGpxPreview({ fitBounds: false });
    }, 220);
  }

  async function readSingleGpxFile(file) {
    return typeof file.text === "function"
      ? await file.text()
      : await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(String(reader.result || ""));
          reader.onerror = () => reject(new Error("Could not read GPX file"));
          reader.readAsText(file);
        });
  }

  async function loadGpxFiles(fileList) {
    const files = Array.from(fileList || []).filter(Boolean);
    if (files.length === 0) return;
    try {
      const texts = [];
      const names = [];
      for (const file of files) {
        const text = await readSingleGpxFile(file);
        if (text && text.trim()) {
          texts.push(text);
          names.push(String(file.name || "track.gpx"));
        }
      }
      if (texts.length === 0) {
        toast("Selected GPX file(s) are empty.", "warning");
        return;
      }
      gpxXmlList = texts;
      gpxXmlText = texts[0];
      gpxFileName = names.length === 1 ? names[0] : `${names[0]} (+${names.length - 1})`;
      if (gpxTrackInfoEl) {
        gpxTrackInfoEl.textContent = `Loaded ${gpxFileName}…`;
        gpxTrackInfoEl.classList.remove("is-muted");
      }
      await runGpxPreview({ fitBounds: true });
    } catch (err) {
      toast(`Failed to read GPX file(s): ${err?.message || "Unknown error"}`, "error");
    }
  }

  async function handleGpxApply() {
    if (busy || gpxLoading || !apiFetch || targetPaths.length === 0 || (gpxXmlList.length === 0 && !gpxXmlText) || !hasGpxApplicableMatches()) {
      return;
    }
    setBusy(true);
    try {
      const res = await apiFetch("/api/geo/gpx/apply", {
        method: "POST",
        body: {
          paths: targetPaths,
          gpx_xml: gpxXmlList[0] || gpxXmlText,
          gpx_xmls: gpxXmlList.length > 0 ? gpxXmlList : undefined,
          timezone_offset_min: getGpxTzOffsetMin(),
          clock_drift_sec: getGpxDriftSec(),
          max_gap_sec: getGpxMaxGapSec(),
        },
      });
      const updated = Number(res?.updated ?? 0);
      const preserved = Number(res?.preserved_existing_gps ?? 0);
      const unmatched = Number(res?.unmatched ?? 0);
      if (typeof onGpsSaved === "function") {
        await onGpsSaved(res, targetPaths);
      }
      const parts = [];
      if (updated > 0) parts.push(`${updated} geotagged to .xmp`);
      if (preserved > 0) parts.push(`🔒 ${preserved} EXIF preserved`);
      if (unmatched > 0) parts.push(`${unmatched} unmatched`);
      const summaryText = parts.length ? parts.join(" · ") : "No changes written";
      toast(`🥾 GPX track applied: ${summaryText}`, updated > 0 ? "success" : "warning");
      close();
    } catch (err) {
      toast(`Failed to apply GPX track: ${err?.message || "Unknown error"}`, "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleSave() {
    if (busy || !apiFetch || targetPaths.length === 0 || !hasValidCoords()) return;
    setBusy(true);
    try {
      const res = await apiFetch("/api/xmp/gps", {
        method: "POST",
        body: {
          paths: targetPaths,
          gps_lat: selectedLat,
          gps_lon: selectedLon,
          clear: false,
        },
      });
      const updated = Number(res?.updated ?? 0);
      const preserved = Number(res?.preserved_existing_gps ?? 0);
      const label =
        String(res?.label || "").trim() ||
        currentPlaceLabel ||
        `${selectedLat.toFixed(4)}, ${selectedLon.toFixed(4)}`;
      if (typeof onGpsSaved === "function") {
        await onGpsSaved(res, targetPaths);
      }
      if (preserved > 0 && updated === 0) {
        toast(
          `🔒 Existing EXIF GPS preserved (${preserved} photo${preserved === 1 ? "" : "s"}) and synced to .xmp — original geotag cannot be overwritten.`,
          "warning"
        );
      } else if (preserved > 0 && updated > 0) {
        toast(
          `📍 Saved GPS (${label}) to ${updated} photo(s) · 🔒 ${preserved} photo(s) kept existing EXIF GPS in .xmp.`,
          "success"
        );
      } else {
        toast(`📍 Saved GPS (${label}) to ${updated} photo(s) (.xmp)`, "success");
      }
      close();
    } catch (err) {
      toast(`Failed to save GPS: ${err?.message || "Unknown error"}`, "error");
    } finally {
      setBusy(false);
    }
  }

  async function handleClear() {
    if (busy || !apiFetch || targetPaths.length === 0) return;
    setBusy(true);
    try {
      const res = await apiFetch("/api/xmp/gps", {
        method: "POST",
        body: {
          paths: targetPaths,
          gps_lat: null,
          gps_lon: null,
          clear: true,
        },
      });
      const updated = Number(res?.updated ?? 0);
      const preserved = Number(res?.preserved_existing_gps ?? 0);
      if (typeof onGpsSaved === "function") {
        await onGpsSaved(res, targetPaths);
      }
      if (preserved > 0 && updated === 0) {
        toast(
          `🔒 Existing EXIF GPS preserved (${preserved} photo${preserved === 1 ? "" : "s"}) in .xmp — embedded camera/phone geotag cannot be cleared.`,
          "warning"
        );
      } else if (preserved > 0 && updated > 0) {
        toast(
          `Cleared GPS from ${updated} photo(s) · 🔒 ${preserved} photo(s) kept existing EXIF GPS in .xmp.`,
          "success"
        );
      } else {
        toast(`Cleared GPS from ${updated} photo(s) (.xmp)`, "success");
      }
      close();
    } catch (err) {
      toast(`Failed to clear GPS: ${err?.message || "Unknown error"}`, "error");
    } finally {
      setBusy(false);
    }
  }

  function onWindowMouseMove(e) {
    if (!dragging || !viewportEl) return;
    const dx = e.clientX - dragStartClientX;
    const dy = e.clientY - dragStartClientY;
    if (Math.abs(dx) > 4 || Math.abs(dy) > 4) {
      dragMoved = true;
    }
    const worldPx = 256 * Math.pow(2, zoom);
    centerX = clamp(dragStartCenterX - dx / worldPx, 0.02, 0.98);
    centerY = clamp(dragStartCenterY - dy / worldPx, 0.04, 0.96);
    updateViewport();
  }

  function onWindowMouseUp(e) {
    if (!dragging) return;
    const wasMoved = dragMoved;
    dragging = false;
    viewportEl?.classList.remove("is-dragging");
    if (!wasMoved && activeTab === "pin" && viewportEl && e.button === 0) {
      const rect = viewportEl.getBoundingClientRect();
      if (
        e.clientX >= rect.left &&
        e.clientX <= rect.right &&
        e.clientY >= rect.top &&
        e.clientY <= rect.bottom &&
        rect.width > 0 &&
        rect.height > 0
      ) {
        const worldPx = 256 * Math.pow(2, zoom);
        const mx = centerX + (e.clientX - rect.left - rect.width / 2) / worldPx;
        const my = centerY + (e.clientY - rect.top - rect.height / 2) / worldPx;
        const { lat, lon } = mercatorToLonLat(mx, my);
        setCoordinates(lat, lon, {
          updateInputs: true,
          reverse: true,
          label: null,
          panZoom: null,
          dropAnim: true,
        });
      }
    }
    dragMoved = false;
  }

  function onWindowResize() {
    if (isOpen()) {
      updateViewport();
    }
  }

  function bindEvents() {
    if (!modalEl) return;

    btnClose?.addEventListener("click", close);
    btnCancel?.addEventListener("click", close);
    btnSave?.addEventListener("click", handleSave);
    btnClear?.addEventListener("click", handleClear);

    btnTabPin?.addEventListener("click", () => {
      if (!busy) setActiveTab("pin");
    });
    btnTabGpx?.addEventListener("click", () => {
      if (!busy) setActiveTab("gpx");
    });

    btnGpxChoose?.addEventListener("click", () => {
      if (!busy && !gpxLoading) gpxFileInputEl?.click();
    });
    gpxFileInputEl?.addEventListener("change", () => {
      const files = gpxFileInputEl.files ? Array.from(gpxFileInputEl.files) : [];
      gpxFileInputEl.value = "";
      if (files.length > 0) loadGpxFiles(files);
    });
    gpxPanelEl?.addEventListener("dragover", (e) => {
      e.preventDefault();
      gpxPanelEl.classList.add("is-dragover");
    });
    gpxPanelEl?.addEventListener("dragleave", (e) => {
      if (!gpxPanelEl.contains(e.relatedTarget)) {
        gpxPanelEl.classList.remove("is-dragover");
      }
    });
    gpxPanelEl?.addEventListener("drop", (e) => {
      e.preventDefault();
      gpxPanelEl.classList.remove("is-dragover");
      if (busy || gpxLoading) return;
      const files = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
      if (files.length > 0) loadGpxFiles(files);
    });

    gpxTzOffsetEl?.addEventListener("change", scheduleGpxPreview);
    gpxDriftSecEl?.addEventListener("input", scheduleGpxPreview);
    gpxDriftSecEl?.addEventListener("change", scheduleGpxPreview);
    gpxMaxGapEl?.addEventListener("change", scheduleGpxPreview);
    btnGpxApply?.addEventListener("click", handleGpxApply);

    modalEl.addEventListener("click", (e) => {
      if (e.target === modalEl && !busy) {
        close();
      }
    });

    btnZoomIn?.addEventListener("click", () => zoomDelta(1.2));
    btnZoomOut?.addEventListener("click", () => zoomDelta(-1.2));
    btnReset?.addEventListener("click", resetView);

    viewportEl?.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        zoomDelta(e.deltaY < 0 ? 0.6 : -0.6, e.clientX, e.clientY);
      },
      { passive: false }
    );

    viewportEl?.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest(".map-osm-attribution")) return;
      dragging = true;
      dragMoved = false;
      dragStartClientX = e.clientX;
      dragStartClientY = e.clientY;
      dragStartCenterX = centerX;
      dragStartCenterY = centerY;
      viewportEl.classList.add("is-dragging");
      hideSearchDropdown();
    });

    searchInputEl?.addEventListener("input", () => {
      clearTimeout(searchDebounceTimer);
      const q = searchInputEl.value;
      if (!String(q || "").trim()) {
        hideSearchDropdown();
        return;
      }
      searchDebounceTimer = setTimeout(() => {
        runCitySearch(q);
      }, 180);
    });

    searchInputEl?.addEventListener("keydown", (e) => {
      if (!searchResults.length) {
        if (e.key === "Escape") {
          e.stopPropagation();
          close();
        }
        return;
      }
      if (e.key === "ArrowDown") {
        e.preventDefault();
        activeSearchIndex = (activeSearchIndex + 1) % searchResults.length;
        renderSearchResults();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        activeSearchIndex = (activeSearchIndex - 1 + searchResults.length) % searchResults.length;
        renderSearchResults();
      } else if (e.key === "Enter") {
        e.preventDefault();
        const picked = searchResults[activeSearchIndex >= 0 ? activeSearchIndex : 0];
        if (picked) selectSearchResult(picked);
      } else if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        hideSearchDropdown();
      }
    });

    searchResultsEl?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-geo-idx]");
      if (!btn) return;
      const idx = Number(btn.dataset.geoIdx);
      if (Number.isInteger(idx) && searchResults[idx]) {
        selectSearchResult(searchResults[idx]);
      }
    });

    modalEl.addEventListener("mousedown", (e) => {
      if (!e.target.closest(".geo-assign-search-wrap")) {
        hideSearchDropdown();
      }
    });

    latInputEl?.addEventListener("input", handleManualCoordInput);
    lonInputEl?.addEventListener("input", handleManualCoordInput);

    window.addEventListener("mousemove", onWindowMouseMove);
    window.addEventListener("mouseup", onWindowMouseUp);
    window.addEventListener("resize", onWindowResize);
  }

  async function open(paths, initialCoords = null) {
    if (!modalEl) return;
    const cleanPaths = (Array.isArray(paths) ? paths : [paths]).map((p) => String(p || "").trim()).filter(Boolean);
    if (cleanPaths.length === 0) return;

    previousFocusEl = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    targetPaths = cleanPaths;
    busy = false;
    dragging = false;
    dragMoved = false;

    if (countPillEl) {
      countPillEl.textContent = `${cleanPaths.length} photo${cleanPaths.length === 1 ? "" : "s"}`;
    }
    if (searchInputEl) searchInputEl.value = "";
    hideSearchDropdown();

    initDefaultGpxControls();
    resetGpxState();
    setActiveTab("pin");

    const initLat = initialCoords?.lat ?? initialCoords?.gps_lat;
    const initLon = initialCoords?.lon ?? initialCoords?.gps_lon;
    const hasInit =
      initLat !== null &&
      initLat !== undefined &&
      initLon !== null &&
      initLon !== undefined &&
      Number.isFinite(Number(initLat)) &&
      Number.isFinite(Number(initLon));

    if (hasInit) {
      selectedLat = clamp(Number(initLat), -90, 90);
      selectedLon = clamp(Number(initLon), -180, 180);
      const [mx, my] = lonLatToMercator(selectedLon, selectedLat);
      centerX = clamp(mx, 0.02, 0.98);
      centerY = clamp(my, 0.04, 0.96);
      zoom = 9;
      syncCoordInputs();
      const initLabel = String(initialCoords?.label || "").trim();
      if (initLabel) {
        setPlaceLabel(initLabel, false);
      } else {
        scheduleReverseLookup(selectedLat, selectedLon, 40);
      }
    } else {
      selectedLat = null;
      selectedLon = null;
      centerX = DEFAULT_CENTER_X;
      centerY = DEFAULT_CENTER_Y;
      zoom = DEFAULT_ZOOM;
      syncCoordInputs();
      setPlaceLabel("Click anywhere on the map or search a city", true);
    }

    syncButtons();
    modalEl.classList.remove("hidden");
    renderMapStage();

    requestAnimationFrame(() => {
      updateViewport();
      searchInputEl?.focus();
    });

    await ensureMapConfig();
    if (isOpen()) {
      renderMapStage();
    }
  }

  function close() {
    if (!modalEl || modalEl.classList.contains("hidden")) return;
    modalEl.classList.add("hidden");
    dragging = false;
    dragMoved = false;
    clearTimeout(searchDebounceTimer);
    clearTimeout(reverseDebounceTimer);
    clearTimeout(manualInputDebounceTimer);
    clearTimeout(gpxPreviewTimer);
    gpxPreviewSeq++;
    hideSearchDropdown();
    if (previousFocusEl && previousFocusEl.isConnected) {
      try {
        previousFocusEl.focus();
      } catch {
        // Ignore focus errors
      }
    }
    previousFocusEl = null;
  }

  bindEvents();

  return {
    open,
    close,
    isOpen,
  };
}
