/**
 * DupFinder Pro v9.3.0 (Phase 5a) — Web-Mercator Offline Natural Earth Vector Map + Opt-in Same-Origin Street Tiles
 * Zero-Build Vanilla ES Module — Zero external URLs, strict CSP compliant (zero inline event handlers).
 */

import { t } from "./utils.js";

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

// Lightweight built-in fallback continents (lon/lat polygons projected to Web Mercator) when Natural Earth GeoJSON is not yet downloaded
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

export class WorldMapView {
  constructor(containerEl, options = {}) {
    this.containerEl = containerEl;
    this.apiFetch = options.apiFetch;
    this.showToast = options.showToast || (() => {});
    this.onSelectRegion = options.onSelectRegion || null;
    this.onSpotTimeTravel = options.onSpotTimeTravel || null;
    this.onOpenPhotobook = options.onOpenPhotobook || null;
    this.onOpenGpsAssign = options.onOpenGpsAssign || null;
    this.onOpenProofing = options.onOpenProofing || null;
    this.onOpenTripInGrid = options.onOpenTripInGrid || null;
    this.tripsOpen = false;
    this.tripsLoading = false;
    this.trips = [];
    this.activeTripId = null;
    this.activeDayNum = null;
    this.lastExportedStory = null;
    this.lastProofingSession = null;
    this.storyPreview = null;
    this.storyPreviewMaxDim = 960;
    this.storyPreviewPerDay = 6;
    this.storyExporting = false;

    this.zoom = 1.8; // continuous Web Mercator zoom [1..16]
    this.centerX = 0.5; // normalized Mercator [0..1]
    this.centerY = 0.42;
    this.clusters = [];
    this.totalGeotagged = 0;
    this.onlineTiles = false;
    this.tileStyle = "dark";
    this.offlineGeojsonInstalled = false;
    this.geojsonPaths = null;
    this.downloadingOfflineMap = false;

    this.lastFetchedZoomLevel = null;
    this.zoomDebounceTimer = null;
    this._staleTileTimer = null;
    this._dragRafId = 0;

    this.dragging = false;
    this.dragMoved = false;
    this.dragStartClientX = 0;
    this.dragStartClientY = 0;
    this.dragStartCenterX = 0.5;
    this.dragStartCenterY = 0.42;

    this.rootId = null;
    this.rootIds = [];
    this.includeOffline = true;
    this.tooltipEl = null;
    this._stageEl = null;

    this._onWindowMove = (e) => {
      if (!this.dragging || !this._stageEl) return;
      const dx = e.clientX - this.dragStartClientX;
      const dy = e.clientY - this.dragStartClientY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) this.dragMoved = true;
      const worldPx = 256 * Math.pow(2, this.zoom);
      this.centerX = clamp(this.dragStartCenterX - dx / worldPx, 0.02, 0.98);
      this.centerY = clamp(this.dragStartCenterY - dy / worldPx, 0.04, 0.96);
      if (!this._dragRafId) {
        this._dragRafId = window.requestAnimationFrame(() => {
          this._dragRafId = 0;
          this._updateViewport();
        });
      }
    };

    this._onWindowUp = () => {
      if (!this.dragging) return;
      this.dragging = false;
      this._stageEl?.classList.remove("is-dragging");
      // Reset dragMoved on next tick so subsequent clicks on cluster pins always fire
      setTimeout(() => {
        this.dragMoved = false;
      }, 0);
    };

    this._onWindowResize = () => {
      if (this._stageEl && !this.containerEl?.classList.contains("hidden")) {
        this._updateViewport();
      }
    };

    this._resizeRafId = 0;
    this._resizeObserver =
      typeof ResizeObserver !== "undefined" && this.containerEl
        ? new ResizeObserver(() => {
            if (!this._stageEl || this.containerEl?.classList.contains("hidden")) return;
            if (this._resizeRafId) return;
            this._resizeRafId = window.requestAnimationFrame(() => {
              this._resizeRafId = 0;
              this._updateViewport();
            });
          })
        : null;
    if (this._resizeObserver && this.containerEl) {
      this._resizeObserver.observe(this.containerEl);
    }
  }

  _apiZoomLevel() {
    return clamp(Math.round(this.zoom), 1, 16);
  }

  async load({ rootId = null, rootIds = null, includeOffline = true } = {}) {
    const nextRootIds = Array.isArray(rootIds)
      ? rootIds.map((r) => String(r)).filter(Boolean)
      : (rootId !== null && rootId !== undefined ? [String(rootId)] : []);
    const nextInc = Boolean(includeOffline);
    const scopeChanged =
      String(this.rootId ?? "") !== String(rootId ?? "") ||
      this.includeOffline !== nextInc ||
      this.rootIds.join(",") !== nextRootIds.join(",");
    this.rootId = rootId;
    this.rootIds = nextRootIds;
    this.includeOffline = nextInc;
    if (scopeChanged) {
      this.trips = [];
      this.activeTripId = null;
      this.activeDayNum = null;
    }
    await this.fetchClusters(true);
  }

  async _ensureGeojsonLoaded() {
    if (this.geojsonPaths !== null || !this.offlineGeojsonInstalled || !this.apiFetch) return;
    try {
      const data = await this.apiFetch("/api/map/geojson");
      if (Array.isArray(data?.features) && data.features.length > 0) {
        this.geojsonPaths = geojsonToSvgPaths(data);
      } else {
        this.geojsonPaths = [];
      }
    } catch {
      this.geojsonPaths = [];
    }
  }

  async fetchClusters(force = false) {
    if (!this.containerEl || !this.apiFetch) return;
    const zLevel = this._apiZoomLevel();
    if (!force && this.lastFetchedZoomLevel === zLevel && this.clusters.length > 0) {
      this._updateViewport();
      return;
    }
    this.lastFetchedZoomLevel = zLevel;
    try {
      const params = new URLSearchParams({
        zoom: String(zLevel),
        include_offline: this.includeOffline ? "true" : "false",
      });
      if (Array.isArray(this.rootIds) && this.rootIds.length > 0) {
        params.set("root_ids", this.rootIds.join(","));
      } else if (this.rootId !== null && this.rootId !== undefined) {
        params.set("root_id", String(this.rootId));
      }
      const prevOnlineTiles = this.onlineTiles;
      const prevTileStyle = this.tileStyle;
      const prevGeoInstalled = this.offlineGeojsonInstalled;
      const prevGeotagged = this.totalGeotagged;
      const data = await this.apiFetch(`/api/library/map?${params.toString()}`);
      this.totalGeotagged = Number(data?.total_geotagged ?? 0);
      this.clusters = Array.isArray(data?.clusters) ? data.clusters : [];
      if (typeof data?.online_tiles === "boolean") this.onlineTiles = data.online_tiles;
      if (typeof data?.tile_style === "string" && data.tile_style) this.tileStyle = data.tile_style;
      if (typeof data?.offline_geojson_installed === "boolean") {
        this.offlineGeojsonInstalled = data.offline_geojson_installed;
      }
      if (!this.onlineTiles && this.offlineGeojsonInstalled && this.geojsonPaths === null) {
        await this._ensureGeojsonLoaded();
      }
      const canFastRefresh =
        Boolean(this._stageEl && this._stageEl.isConnected) &&
        this.totalGeotagged > 0 &&
        prevGeotagged > 0 &&
        this.onlineTiles === prevOnlineTiles &&
        this.tileStyle === prevTileStyle &&
        this.offlineGeojsonInstalled === prevGeoInstalled;
      if (canFastRefresh) {
        this._refreshPinsDom();
      } else {
        this.render();
      }
    } catch (err) {
      this.containerEl.innerHTML = `<div class="empty-state"><h3>World Map Unavailable</h3><p>${escHtml(err.message)}</p></div>`;
    }
  }

  async setMapMode(modeVal) {
    const isOnline = modeVal !== "offline";
    const nextStyle = isOnline ? modeVal : this.tileStyle;
    try {
      const res = await this.apiFetch("/api/map/settings", {
        method: "POST",
        body: { online_tiles: isOnline, tile_style: nextStyle },
      });
      this.onlineTiles = Boolean(res?.online_tiles);
      this.tileStyle = String(res?.tile_style || nextStyle || "dark");
      if (typeof res?.offline_geojson_installed === "boolean") {
        this.offlineGeojsonInstalled = res.offline_geojson_installed;
      }
      if (!this.onlineTiles && this.offlineGeojsonInstalled && this.geojsonPaths === null) {
        await this._ensureGeojsonLoaded();
      }
      this.render();
    } catch (err) {
      this.showToast(`Failed to update map mode: ${err.message}`, "error");
    }
  }

  async downloadOfflineGeojson() {
    if (this.downloadingOfflineMap || !this.apiFetch) return;
    this.downloadingOfflineMap = true;
    this.render();
    this.showToast("Downloading Natural Earth offline vector map (0.8 MB)…", "info");
    try {
      await this.apiFetch("/api/models/download", {
        method: "POST",
        body: { model_id: "world-map-geojson" },
      });
      this.offlineGeojsonInstalled = true;
      this.geojsonPaths = null;
      await this._ensureGeojsonLoaded();
      this.showToast("Natural Earth offline map installed!", "success");
    } catch (err) {
      this.showToast(`Offline map download failed: ${err.message}`, "error");
    } finally {
      this.downloadingOfflineMap = false;
      this.render();
    }
  }

  _scheduleZoomFetch() {
    clearTimeout(this.zoomDebounceTimer);
    this.zoomDebounceTimer = setTimeout(() => {
      const zLevel = this._apiZoomLevel();
      if (zLevel !== this.lastFetchedZoomLevel) {
        this.fetchClusters(true);
      }
    }, 180);
  }

  zoomDelta(delta, anchorClientX = null, anchorClientY = null) {
    const prevZoom = this.zoom;
    const nextZoom = clamp(prevZoom + delta, 1, 16);
    if (Math.abs(nextZoom - prevZoom) < 0.001) return;

    const stageRect = this._stageEl?.getBoundingClientRect();
    if (stageRect && anchorClientX !== null && anchorClientY !== null && stageRect.width > 0 && stageRect.height > 0) {
      const prevWorldPx = 256 * Math.pow(2, prevZoom);
      const nextWorldPx = 256 * Math.pow(2, nextZoom);
      const offX = anchorClientX - stageRect.left - stageRect.width / 2;
      const offY = anchorClientY - stageRect.top - stageRect.height / 2;
      const anchorMercX = this.centerX + offX / prevWorldPx;
      const anchorMercY = this.centerY + offY / prevWorldPx;
      this.zoom = nextZoom;
      this.centerX = clamp(anchorMercX - offX / nextWorldPx, 0.02, 0.98);
      this.centerY = clamp(anchorMercY - offY / nextWorldPx, 0.04, 0.96);
    } else {
      this.zoom = nextZoom;
    }

    this._updateViewport();
    this._scheduleZoomFetch();
  }

  resetView() {
    this.zoom = 1.8;
    this.centerX = 0.5;
    this.centerY = 0.42;
    this._updateViewport();
    this._scheduleZoomFetch();
  }

  _hideTooltip() {
    if (this.tooltipEl) this.tooltipEl.classList.add("hidden");
  }

  _showTooltip(cluster, clientX, clientY) {
    if (!this.tooltipEl || !cluster || !this._stageEl) return;
    const label = String(cluster.label || `${Number(cluster.lat).toFixed(2)}, ${Number(cluster.lon).toFixed(2)}`);
    const cnt = Number(cluster.count || 0);
    const sampleUrl = cluster.sample_path
      ? `/api/survey/tile?path=${encodeURIComponent(cluster.sample_path)}&size=160`
      : "";

    this.tooltipEl.innerHTML = `
      ${sampleUrl ? `<img class="map-tooltip-thumb" src="${escHtml(sampleUrl)}" alt="${escHtml(label)}" />` : ""}
      <div class="map-tooltip-info">
        <div class="map-tooltip-label">${escHtml(label)}</div>
        <div class="map-tooltip-count">${cnt.toLocaleString()} photo${cnt === 1 ? "" : "s"} &middot; Click to filter &middot; Right-click: Then &amp; Now</div>
      </div>
    `;
    const thumbImg = this.tooltipEl.querySelector(".map-tooltip-thumb");
    if (thumbImg) {
      thumbImg.addEventListener("error", () => {
        thumbImg.style.display = "none";
      });
    }
    this.tooltipEl.classList.remove("hidden");
    const stageRect = this._stageEl.getBoundingClientRect();
    const tipW = this.tooltipEl.offsetWidth || 210;
    const tipH = this.tooltipEl.offsetHeight || 72;
    let left = clientX - stageRect.left + 14;
    if (left + tipW > stageRect.width - 10) {
      left = clientX - stageRect.left - tipW - 14;
    }
    left = clamp(left, 8, Math.max(8, stageRect.width - tipW - 8));
    let top = clientY - stageRect.top - tipH * 0.5;
    top = clamp(top, 8, Math.max(8, stageRect.height - tipH - 8));
    this.tooltipEl.style.left = `${Math.round(left)}px`;
    this.tooltipEl.style.top = `${Math.round(top)}px`;
  }

  _updateViewport() {
    if (!this._stageEl) return;
    const rect = this._stageEl.getBoundingClientRect();
    const stageW = rect.width || 900;
    const stageH = rect.height || 460;
    const worldPx = 256 * Math.pow(2, this.zoom);

    const zoomLbl = this.containerEl?.querySelector("#lib-map-zoom-label");
    if (zoomLbl) zoomLbl.textContent = `Z${this.zoom.toFixed(1)}`;

    // 1. Update Offline Vector SVG viewBox
    const svg = this._stageEl.querySelector(".lib-map-svg");
    if (svg && !this.onlineTiles) {
      const vw = (stageW / worldPx) * 1000;
      const vh = (stageH / worldPx) * 1000;
      const vx = this.centerX * 1000 - vw / 2;
      const vy = this.centerY * 1000 - vh / 2;
      svg.setAttribute("viewBox", `${vx.toFixed(2)} ${vy.toFixed(2)} ${vw.toFixed(2)} ${vh.toFixed(2)}`);
    }

    // 2. Update Slippy Street Tiles layer (100% same-origin /api/map/tile/{style}/{z}/{x}/{y})
    const tilesLayer = this._stageEl.querySelector(".map-tiles-layer");
    if (tilesLayer && this.onlineTiles) {
      const tz = clamp(Math.round(this.zoom), 1, 16);
      const numTiles = Math.pow(2, tz);
      const tilePx = worldPx / numTiles;
      const originX = stageW / 2 - this.centerX * worldPx;
      const originY = stageH / 2 - this.centerY * worldPx;

      const txMin = Math.floor(-originX / tilePx);
      const txMax = Math.ceil((stageW - originX) / tilePx) - 1;
      const tyMin = Math.max(0, Math.floor(-originY / tilePx));
      const tyMax = Math.min(numTiles - 1, Math.ceil((stageH - originY) / tilePx) - 1);

      const wantedKeys = new Set();
      const existingByKey = new Map();
      tilesLayer.querySelectorAll("img.map-tile-img").forEach((img) => {
        existingByKey.set(img.dataset.tileKey, img);
      });

      const frag = document.createDocumentFragment();
      const sizeCss = `${Math.ceil(tilePx) + 1}px`;
      let pendingNewCount = 0;
      const cleanupStale = () => {
        tilesLayer.querySelectorAll("img.map-tile-img[data-stale='1']").forEach((el) => el.remove());
      };
      for (let ty = tyMin; ty <= tyMax; ty++) {
        for (let tx = txMin; tx <= txMax; tx++) {
          const txWrapped = ((tx % numTiles) + numTiles) % numTiles;
          const key = `osm/${tz}/${txWrapped}/${ty}/${tx}`;
          wantedKeys.add(key);
          const leftPx = Math.round(originX + tx * tilePx);
          const topPx = Math.round(originY + ty * tilePx);
          let img = existingByKey.get(key);
          if (!img) {
            img = document.createElement("img");
            img.className = "map-tile-img";
            img.dataset.tileKey = key;
            img.dataset.tz = String(tz);
            img.alt = "";
            img.draggable = false;
            img.decoding = "async";
            img.style.zIndex = "2";
            pendingNewCount += 1;
            const onSettled = () => {
              pendingNewCount = Math.max(0, pendingNewCount - 1);
              if (pendingNewCount === 0) cleanupStale();
            };
            img.addEventListener("load", onSettled, { once: true });
            img.addEventListener(
              "error",
              () => {
                img.style.opacity = "0";
                onSettled();
              },
              { once: true }
            );
            img.src = `/api/map/tile/osm/${tz}/${txWrapped}/${ty}?v=2`;
            frag.appendChild(img);
          } else {
            img.removeAttribute("data-stale");
            img.style.zIndex = "2";
          }
          img.style.left = `${leftPx}px`;
          img.style.top = `${topPx}px`;
          img.style.width = sizeCss;
          img.style.height = sizeCss;
        }
      }
      for (const [key, img] of existingByKey.entries()) {
        if (!wantedKeys.has(key)) {
          if (pendingNewCount > 0 && img.complete && img.naturalWidth > 0) {
            img.dataset.stale = "1";
            img.style.zIndex = "1";
          } else {
            img.remove();
          }
        }
      }
      if (pendingNewCount > 0) {
        clearTimeout(this._staleTileTimer);
        this._staleTileTimer = setTimeout(cleanupStale, 900);
      }
      tilesLayer.appendChild(frag);
    }

    // 3. Position Glowing Cluster Pins in exact screen coordinates
    const pinsLayer = this._stageEl.querySelector(".map-pins-layer");
    if (pinsLayer) {
      pinsLayer.querySelectorAll(".map-pin-btn").forEach((pinEl) => {
        const mx = Number(pinEl.dataset.mx);
        const my = Number(pinEl.dataset.my);
        const px = (mx - this.centerX) * worldPx + stageW / 2;
        const py = (my - this.centerY) * worldPx + stageH / 2;
        const visible = px >= -40 && px <= stageW + 40 && py >= -40 && py <= stageH + 40;
        pinEl.classList.toggle("hidden", !visible);
        if (visible) {
          pinEl.style.left = `${px.toFixed(1)}px`;
          pinEl.style.top = `${py.toFixed(1)}px`;
        }
      });
    }

    // 4. Draw Active Trip Chronological Route Polyline & Day Markers (v9.29.1)
    this._renderTripRouteSvg(worldPx, stageW, stageH);
  }

  _getActiveTrip() {
    if (!this.activeTripId || !Array.isArray(this.trips)) return null;
    return this.trips.find((t) => t.trip_id === this.activeTripId) || null;
  }

  _renderTripRouteSvg(worldPx, stageW, stageH) {
    const svg = this._stageEl?.querySelector("#lib-map-route-svg");
    if (!svg) return;
    const trip = this._getActiveTrip();
    if (!trip || !Array.isArray(trip.route_points) || trip.route_points.length < 1) {
      svg.innerHTML = "";
      return;
    }
    const pts = trip.route_points.map((pt) => {
      const [mx, my] = lonLatToMercator(pt.lon, pt.lat);
      const px = (mx - this.centerX) * worldPx + stageW / 2;
      const py = (my - this.centerY) * worldPx + stageH / 2;
      return { px, py, day: pt.day, place: pt.place || "" };
    });
    const poly = pts.map((p) => `${p.px.toFixed(1)},${p.py.toFixed(1)}`).join(" ");
    const daySeen = new Set();
    const markers = [];
    for (const p of pts) {
      if (daySeen.has(p.day)) continue;
      daySeen.add(p.day);
      const isFocusedDay = this.activeDayNum === p.day;
      markers.push(`
        <g class="map-route-day-node ${isFocusedDay ? "is-active" : ""}">
          <circle cx="${p.px.toFixed(1)}" cy="${p.py.toFixed(1)}" r="${isFocusedDay ? 12 : 10}" />
          <text x="${p.px.toFixed(1)}" y="${(p.py + 3.5).toFixed(1)}" text-anchor="middle">D${p.day}</text>
        </g>
      `);
    }
    svg.innerHTML = `
      ${pts.length >= 2 ? `<polyline class="map-route-line" points="${poly}" />` : ""}
      ${markers.join("")}
    `;
  }

  _fitRoutePoints(points) {
    if (!Array.isArray(points) || !points.length || !this._stageEl) return;
    let minX = 1, maxX = 0, minY = 1, maxY = 0;
    for (const pt of points) {
      const [mx, my] = lonLatToMercator(pt.lon, pt.lat);
      if (mx < minX) minX = mx;
      if (mx > maxX) maxX = mx;
      if (my < minY) minY = my;
      if (my > maxY) maxY = my;
    }
    this.centerX = clamp((minX + maxX) / 2, 0, 1);
    this.centerY = clamp((minY + maxY) / 2, 0, 1);
    const span = Math.max(maxX - minX, maxY - minY, 0.002);
    const rect = this._stageEl.getBoundingClientRect();
    const baseSize = Math.max(256, Math.min(rect.width || 640, rect.height || 420));
    const targetZoom = Math.log2((baseSize * 0.65) / (span * 256));
    this.zoom = clamp(targetZoom, 1.5, 13.0);
    const zLbl = this.containerEl?.querySelector("#lib-map-zoom-label");
    if (zLbl) zLbl.textContent = `Z${this.zoom.toFixed(1)}`;
    this._updateViewport();
    this._scheduleZoomFetch();
  }

  async toggleTripsPanel() {
    this.tripsOpen = !this.tripsOpen;
    if (this.tripsOpen && !this.trips.length && typeof this.apiFetch === "function") {
      this.tripsLoading = true;
      this.render();
      try {
        const res = await this.apiFetch("/api/library/trips?min_photos=2&max_trips=40");
        this.trips = Array.isArray(res?.trips) ? res.trips : [];
        if (this.trips.length && !this.activeTripId) {
          this.activeTripId = this.trips[0].trip_id;
        }
      } catch (err) {
        this.showToast(`Could not load trips: ${err?.message || err}`, "error");
      } finally {
        this.tripsLoading = false;
      }
    }
    this.render();
    const active = this._getActiveTrip();
    if (this.tripsOpen && active?.route_points?.length) {
      this._fitRoutePoints(active.route_points);
    }
  }

  _getTripHighlightPaths(trip) {
    if (!trip || !Array.isArray(trip.chapters)) return [];
    const seen = new Set();
    const out = [];
    for (const ch of trip.chapters) {
      for (const hi of ch.highlights || []) {
        const p = String(hi?.path || "").trim();
        if (p && !seen.has(p)) {
          seen.add(p);
          out.push(p);
        }
      }
    }
    return out;
  }

  _getTripAllPaths(trip) {
    if (!trip || !Array.isArray(trip.chapters)) return [];
    const seen = new Set();
    const out = [];
    for (const ch of trip.chapters) {
      for (const raw of ch.paths || []) {
        const p = String(raw || "").trim();
        if (p && !seen.has(p)) {
          seen.add(p);
          out.push(p);
        }
      }
    }
    return out.length ? out : this._getTripHighlightPaths(trip);
  }

  async openTripInProofing() {
    const active = this._getActiveTrip();
    if (!active) return;
    const allPaths = this._getTripAllPaths(active);
    const paths = allPaths.slice(0, 1000);
    if (!paths.length) {
      this.showToast("No photos available for this trip.", "warning");
      return;
    }
    const tripTitle = String(active.title || "Trip Proofing").slice(0, 120);
    if (typeof this.onOpenProofing === "function") {
      this.onOpenProofing({ paths, title: tripTitle });
      return;
    }
    if (typeof this.apiFetch !== "function") return;
    try {
      const res = await this.apiFetch("/api/proofing/sessions", {
        method: "POST",
        body: {
          title: tripTitle,
          paths,
        },
      });
      const sess = res?.session || res || {};
      const token = String(sess.token || "").trim();
      const relUrl = token ? `/proofing/${encodeURIComponent(token)}` : "";
      const fullUrl = String(res?.lan_url || "").trim() || (relUrl ? `${window.location.origin}${relUrl}` : "");
      this.lastProofingSession = token
        ? { token, url: fullUrl, relUrl: fullUrl, title: String(active.title || "Trip Proofing"), count: paths.length, showQr: true }
        : null;
      this.showToast(`Proofing session created (${paths.length} trip highlights).`, "success");
      this.render();
    } catch (err) {
      this.showToast(`Could not create proofing session: ${err?.message || err}`, "error");
    }
  }

  async openStoryPreview() {
    if (!this.activeTripId || typeof this.apiFetch !== "function") return;
    try {
      const res = await this.apiFetch("/api/library/trips/preview-story", {
        method: "POST",
        body: {
          trip_id: this.activeTripId,
          max_photos_per_day: this.storyPreviewPerDay,
        },
      });
      this.storyPreview = res;
      this.lastExportedStory = null;
      this.render();
    } catch (err) {
      this.showToast(`Could not load story preview: ${err?.message || err}`, "error");
    }
  }

  closeStoryPreview() {
    if (!this.storyPreview) return;
    this.storyPreview = null;
    this.render();
  }

  _buildStoryPreviewModalHtml() {
    const pv = this.storyPreview;
    if (!pv) return "";
    const chapters = Array.isArray(pv.chapters) ? pv.chapters : [];
    const totalHighlights = chapters.reduce(
      (acc, ch) => acc + Math.min(this.storyPreviewPerDay, (ch.highlights || []).length),
      0
    );
    const metaParts = [
      `${pv.day_count || chapters.length} days`,
      `${totalHighlights} highlight photos`,
    ];
    if (pv.distance_km > 0) metaParts.push(`${pv.distance_km} km`);
    if (pv.people?.length) metaParts.push(`With: ${pv.people.slice(0, 5).join(", ")}`);

    const chaptersHtml = chapters
      .map((ch) => {
        const imgs = (ch.highlights || [])
          .slice(0, this.storyPreviewPerDay)
          .map((hi) => {
            const url = `/api/thumbnail?path=${encodeURIComponent(hi.path || "")}&size=256`;
            return `<figure class="trip-pv-card"><img src="${url}" alt="${escHtml(hi.filename || "")}" loading="lazy"/><figcaption>${escHtml(hi.filename || "")}</figcaption></figure>`;
          })
          .join("");
        return `<div class="trip-pv-chapter"><div class="trip-pv-ch-title">${escHtml(ch.title || "")}</div><div class="trip-pv-grid">${imgs}</div></div>`;
      })
      .join("");

    const resultHtml = this.lastExportedStory?.path
      ? `<div class="trip-pv-result">
           <span class="map-trip-export-name" title="${escHtml(this.lastExportedStory.path)}">${escHtml(this.lastExportedStory.filename || "story.html")}</span>
           <div class="map-trip-export-actions">
             <button type="button" class="btn btn-primary btn-xs" id="btn-pv-story-open" title="Open exported Travel Story in your browser">Open in Browser</button>
             <button type="button" class="btn btn-secondary btn-xs" id="btn-pv-story-folder" title="Show exported Travel Story in Explorer">Show in Folder</button>
           </div>
         </div>`
      : "";

    return `
      <div class="trip-story-modal-backdrop" id="trip-story-preview-modal" role="dialog" aria-modal="true" aria-label="Travel Story Preview">
        <div class="trip-story-modal-card">
          <div class="trip-pv-hdr">
            <div>
              <strong>Travel Story Preview</strong>
              <span class="trip-pv-meta">${escHtml(metaParts.join(" · "))}</span>
            </div>
            <button type="button" class="icon-btn icon-btn-sm" id="btn-pv-story-close" title="Close Travel Story Preview" aria-label="Close">&times;</button>
          </div>
          <div class="trip-pv-controls">
            <label class="trip-pv-field trip-pv-field-grow">
              <span>Story Title</span>
              <input type="text" class="input-text" id="input-pv-story-title" title="Custom title for the exported HTML Travel Story" value="${escHtml(pv.title || "")}" maxlength="140" />
            </label>
            <label class="trip-pv-field">
              <span>Image Size</span>
              <select class="input-select" id="select-pv-story-dim" title="Maximum embedded photo dimension (larger = sharper, bigger file)">
                <option value="640" ${this.storyPreviewMaxDim === 640 ? "selected" : ""}>640px (Compact)</option>
                <option value="960" ${this.storyPreviewMaxDim === 960 ? "selected" : ""}>960px (Balanced)</option>
                <option value="1400" ${this.storyPreviewMaxDim === 1400 ? "selected" : ""}>1400px (High)</option>
              </select>
            </label>
            <label class="trip-pv-field">
              <span>Photos / Day</span>
              <select class="input-select" id="select-pv-story-perday" title="Maximum highlight photos included per day chapter">
                <option value="4" ${this.storyPreviewPerDay === 4 ? "selected" : ""}>4 / day</option>
                <option value="6" ${this.storyPreviewPerDay === 6 ? "selected" : ""}>6 / day</option>
                <option value="9" ${this.storyPreviewPerDay === 9 ? "selected" : ""}>9 / day</option>
                <option value="12" ${this.storyPreviewPerDay === 12 ? "selected" : ""}>12 / day</option>
              </select>
            </label>
          </div>
          <div class="trip-pv-body">
            ${pv.route_svg ? `<div class="trip-pv-map">${pv.route_svg}</div>` : ""}
            ${chaptersHtml}
          </div>
          ${resultHtml}
          <div class="trip-pv-footer">
            <button type="button" class="btn btn-ghost btn-sm" id="btn-pv-story-cancel" title="Close without exporting">Cancel</button>
            <button type="button" class="btn btn-primary btn-sm" id="btn-pv-story-export" title="Generate and save a self-contained offline HTML Travel Story" ${this.storyExporting ? "disabled" : ""}>${this.storyExporting ? "Exporting…" : "Export Travel Story (.html)"}</button>
          </div>
        </div>
      </div>
    `;
  }

  _buildTripsDrawerHtml() {
    if (!this.tripsOpen) return "";
    if (this.tripsLoading) {
      return `<aside class="map-trips-drawer" id="lib-map-trips-drawer"><div class="map-trips-empty">Clustering trips&hellip;</div></aside>`;
    }
    if (!this.trips.length) {
      return `<aside class="map-trips-drawer" id="lib-map-trips-drawer"><div class="map-trips-empty">No multi-photo trips detected yet.</div></aside>`;
    }
    const listHtml = this.trips
      .map((trip) => {
        const isActive = trip.trip_id === this.activeTripId;
        const peopleHtml = trip.people?.length ? `<span class="map-trip-meta">With: ${escHtml(trip.people.slice(0, 4).join(", "))}</span>` : "";
        const distHtml = trip.distance_km > 0 ? ` &middot; ${trip.distance_km} km` : "";
        const chaptersHtml = isActive
          ? `<div class="map-trip-chapters">${(trip.chapters || [])
              .map((ch) => {
                const isDayActive = this.activeDayNum === ch.day_number;
                const thumbsHtml = (ch.highlights || [])
                  .slice(0, 4)
                  .map(
                    (h) =>
                      `<img class="map-trip-hi-thumb" src="/api/thumbnail?path=${encodeURIComponent(h.path)}&size=120" alt="${escHtml(h.filename)}" loading="lazy" />`
                  )
                  .join("");
                return `
                  <div class="map-trip-day-btn ${isDayActive ? "is-active" : ""}" data-trip-day="${ch.day_number}" role="button" tabindex="0" title="Zoom map to this day's stops">
                    <div class="map-trip-day-title" style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
                      <span>${escHtml(ch.title)}</span>
                      <button type="button" class="btn btn-secondary btn-xs" data-trip-day-grid="${ch.day_number}" title="Open this day's photos in the Library Grid">${escHtml(t("trip.dayGrid"))}</button>
                    </div>
                    ${thumbsHtml ? `<div class="map-trip-hi-strip">${thumbsHtml}</div>` : ""}
                  </div>
                `;
              })
              .join("")}</div>`
          : "";
        return `
          <div class="map-trip-card ${isActive ? "is-active" : ""}">
            <button type="button" class="map-trip-head" data-trip-id="${escHtml(trip.trip_id)}" title="Focus this trip's route and day chapters on the map">
              <strong>${escHtml(trip.title)}</strong>
              <span class="map-trip-meta">${trip.day_count}d &middot; ${trip.photo_count} photos${distHtml}</span>
              ${peopleHtml}
            </button>
            ${chaptersHtml}
          </div>
        `;
      })
      .join("");
    const exportBannerHtml = this.lastExportedStory?.path
      ? `<div class="map-trip-export-banner">
           <span class="map-trip-export-name" title="${escHtml(this.lastExportedStory.path)}">${escHtml(this.lastExportedStory.filename || "story.html")}</span>
           <div class="map-trip-export-actions">
             <button type="button" class="btn btn-primary btn-xs" id="btn-map-story-open" title="Open exported Travel Story in your browser">Open</button>
             <button type="button" class="btn btn-secondary btn-xs" id="btn-map-story-folder" title="Show exported Travel Story in Explorer">Folder</button>
           </div>
         </div>`
      : "";
    const proofingBannerHtml = this.lastProofingSession?.url
      ? `<div class="map-trip-export-banner">
           <span class="map-trip-export-name" title="${escHtml(this.lastProofingSession.url)}">Proofing Ready (${this.lastProofingSession.count} photos)</span>
           <div class="map-trip-export-actions">
             <button type="button" class="btn btn-primary btn-xs" id="btn-map-proofing-open" title="Open read-only Client Proofing Gallery in a new tab">Open</button>
             <button type="button" class="btn btn-secondary btn-xs" id="btn-map-proofing-qr" title="Show offline scannable QR code for phone or tablet">QR</button>
             <button type="button" class="btn btn-secondary btn-xs" id="btn-map-proofing-copy" title="Copy local Client Proofing URL to clipboard">Copy URL</button>
           </div>
         </div>
         ${
           this.lastProofingSession.showQr
             ? `<div style="display:flex;flex-direction:column;align-items:center;gap:4px;padding:8px;background:#fff;border-bottom:1px solid var(--border);"><img src="/api/proofing/sessions/${encodeURIComponent(this.lastProofingSession.token)}/qr.svg" alt="Proofing QR Code" style="width:140px;height:140px;" /><span style="font-size:10px;color:#334155;word-break:break-all;text-align:center;">${escHtml(this.lastProofingSession.url)}</span></div>`
             : ""
         }`
      : "";
    return `
      <aside class="map-trips-drawer" id="lib-map-trips-drawer" aria-label="Trip Chapters">
        <div class="map-trips-drawer-hdr">
          <strong>Trip Chapters (${this.trips.length})</strong>
          <div style="display:flex;gap:4px;flex-wrap:wrap;">
            <button type="button" class="btn btn-primary btn-xs" id="btn-map-trip-grid" ${this.activeTripId ? "" : "disabled"} title="Open all photos from this trip in the Library Grid (with 1-click return to Map)">${escHtml(t("trip.showInGrid"))}</button>
            <button type="button" class="btn btn-accent-soft btn-xs" id="btn-map-trip-export" ${this.activeTripId ? "" : "disabled"} title="Preview and export active trip as a 100% offline HTML Travel Story">Export Story</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-map-trip-photobook" ${this.activeTripId ? "" : "disabled"} title="Send active trip highlights directly to the Photobook &amp; 300 DPI Builder">Photobook</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-map-trip-proofing" ${this.activeTripId ? "" : "disabled"} title="Create a read-only local Client / Family Proofing Portal session for this trip">Proofing</button>
            <button type="button" class="btn btn-secondary btn-xs" id="btn-map-trip-gpx" ${this.activeTripId ? "" : "disabled"} title="Assign GPS coordinates or match a .gpx Track Log to all photos in this trip">+ GPS / GPX</button>
            <button type="button" class="btn btn-ghost btn-xs" id="btn-map-trips-clear" title="Clear active trip selection and route overlay">Clear</button>
          </div>
        </div>
        ${exportBannerHtml}
        ${proofingBannerHtml}
        <div class="map-trips-list">${listHtml}</div>
      </aside>
    `;
  }

  _buildPinsHtml() {
    return this.clusters
      .map((c, idx) => {
        const [mx, my] = lonLatToMercator(c.lon, c.lat);
        const cnt = Number(c.count || 0);
        const size = Math.round(clamp(24 + Math.log10(Math.max(1, cnt)) * 12, 26, 48));
        const countStr = cnt >= 1000 ? `${(cnt / 1000).toFixed(1)}k` : String(cnt);
        return `
          <button type="button"
                  class="map-pin-btn"
                  data-cluster-idx="${idx}"
                  data-mx="${mx.toFixed(9)}"
                  data-my="${my.toFixed(9)}"
                  style="width:${size}px;height:${size}px;"
                  title="${escHtml(c.label || "Cluster")}: ${cnt.toLocaleString()} photo${cnt === 1 ? "" : "s"} — click to filter, right-click for Spot Time Travel"
                  aria-label="${escHtml(c.label || "Cluster")}: ${cnt} photos">
            <span>${escHtml(countStr)}</span>
          </button>
        `;
      })
      .join("");
  }

  _refreshPinsDom() {
    const pinsLayer = this._stageEl?.querySelector(".map-pins-layer");
    if (!pinsLayer) return;
    pinsLayer.innerHTML = this._buildPinsHtml();
    const metaPill = this.containerEl?.querySelector(".lib-map-meta .selection-pill");
    if (metaPill) {
      metaPill.textContent = `${this.totalGeotagged.toLocaleString()} geotagged · ${this.clusters.length} cluster${this.clusters.length === 1 ? "" : "s"}`;
    }
    this._bindPinEvents(pinsLayer);
    this._updateViewport();
  }

  _bindPinEvents(pinsLayer) {
    if (!pinsLayer) return;
    pinsLayer.querySelectorAll(".map-pin-btn").forEach((pinEl) => {
      const idx = Number(pinEl.dataset.clusterIdx);
      const cluster = this.clusters[idx];
      if (!cluster) return;
      pinEl.addEventListener("mouseenter", (e) => {
        if (!this.dragging) this._showTooltip(cluster, e.clientX, e.clientY);
      });
      pinEl.addEventListener("mousemove", (e) => {
        if (!this.dragging) this._showTooltip(cluster, e.clientX, e.clientY);
      });
      pinEl.addEventListener("mouseleave", () => this._hideTooltip());
      pinEl.addEventListener("click", (e) => {
        e.stopPropagation();
        this._hideTooltip();
        this.onSelectRegion?.({
          lat: Number(cluster.lat),
          lon: Number(cluster.lon),
          lat_min: Number(cluster.lat_min),
          lat_max: Number(cluster.lat_max),
          lon_min: Number(cluster.lon_min),
          lon_max: Number(cluster.lon_max),
          label: String(cluster.label || `${Number(cluster.lat).toFixed(2)}, ${Number(cluster.lon).toFixed(2)}`),
          count: Number(cluster.count || 0),
        });
      });
      pinEl.addEventListener("contextmenu", (e) => {
        e.preventDefault();
        e.stopPropagation();
        this._hideTooltip();
        this.onSpotTimeTravel?.({
          lat: Number(cluster.lat),
          lon: Number(cluster.lon),
          label: String(cluster.label || `${Number(cluster.lat).toFixed(2)}, ${Number(cluster.lon).toFixed(2)}`),
        });
      });
    });
  }

  render() {
    if (!this.containerEl) return;
    if (this.totalGeotagged === 0) {
      this.containerEl.innerHTML = `
        <div class="empty-state">
          <h3>No GPS-Tagged Photos Indexed Yet</h3>
          <p>Sync folders containing photos with GPS EXIF data to explore your archive on the World Map.</p>
        </div>
      `;
      return;
    }

    const activeMode = this.onlineTiles ? this.tileStyle || "dark" : "offline";
    const showDownloadBtn = !this.onlineTiles && !this.offlineGeojsonInstalled;
    const downloadBtnHtml = showDownloadBtn
      ? `<button type="button" class="btn btn-accent-soft btn-xs" id="btn-map-download-offline" ${this.downloadingOfflineMap ? "disabled" : ""} title="Download 0.8 MB Natural Earth country borders for crisp offline vector maps">${this.downloadingOfflineMap ? "Downloading…" : "Download Offline Map (0.8 MB)"}</button>`
      : "";

    const activePaths =
      this.offlineGeojsonInstalled && Array.isArray(this.geojsonPaths) && this.geojsonPaths.length > 0
        ? this.geojsonPaths
        : FALLBACK_MERCATOR_PATHS;

    const activeStyle = this.tileStyle || "dark";
    const baseLayerHtml = this.onlineTiles
      ? `<div class="map-tiles-layer style-${escHtml(activeStyle)}" aria-hidden="true"></div>`
      : `
        <svg class="lib-map-svg" viewBox="0 0 1000 1000" preserveAspectRatio="none" role="img" aria-label="Offline World Map">
          <rect class="map-ocean" x="-2000" y="-2000" width="5000" height="5000" />
          ${buildMercatorGraticuleHtml()}
          ${activePaths.map((d) => `<path class="map-land" d="${d}" />`).join("")}
        </svg>
      `;

    const pinsHtml = this._buildPinsHtml();

    this.containerEl.innerHTML = `
      <div class="lib-map-toolbar">
        <div class="lib-map-meta">
          <strong>World Map</strong>
          <span class="selection-pill">${this.totalGeotagged.toLocaleString()} geotagged &middot; ${this.clusters.length} cluster${this.clusters.length === 1 ? "" : "s"}</span>
          ${downloadBtnHtml}
        </div>
        <div class="lib-map-controls">
          <button type="button" class="btn ${this.tripsOpen ? "btn-primary" : "btn-secondary"} btn-xs" id="btn-map-trips" aria-pressed="${this.tripsOpen ? "true" : "false"}" title="Explore Automatic Trip Chapters & Chronological Travel Routes">Trips</button>
          <select class="input-select select-compact map-style-select" id="select-map-mode" aria-label="Map Layer Style" title="Switch between 100% Offline Vector and Opt-in Street Map Tiles">
            <option value="offline" ${activeMode === "offline" ? "selected" : ""}>Offline Vector</option>
            <option value="dark" ${activeMode === "dark" ? "selected" : ""}>Street Map (Dark)</option>
            <option value="light" ${activeMode === "light" ? "selected" : ""}>Street Map (Light)</option>
            <option value="osm" ${activeMode === "osm" ? "selected" : ""}>Street Map (OSM)</option>
          </select>
          <button type="button" class="btn btn-secondary btn-xs" id="btn-map-zoom-out" title="Zoom Out">&minus;</button>
          <span class="lib-map-zoom-label" id="lib-map-zoom-label">Z${this.zoom.toFixed(1)}</span>
          <button type="button" class="btn btn-secondary btn-xs" id="btn-map-zoom-in" title="Zoom In">+</button>
          <button type="button" class="btn btn-ghost btn-xs" id="btn-map-reset" title="Reset World View">Reset</button>
        </div>
      </div>
      <div class="lib-map-stage">
        ${baseLayerHtml}
        <svg class="map-route-layer" id="lib-map-route-svg" aria-hidden="true"></svg>
        <div class="map-pins-layer">${pinsHtml}</div>
        ${this._buildTripsDrawerHtml()}
        ${this._buildStoryPreviewModalHtml()}
        <div class="map-tooltip hidden" id="lib-map-tooltip" aria-hidden="true"></div>
      </div>
    `;

    this._stageEl = this.containerEl.querySelector(".lib-map-stage");
    this.tooltipEl = this.containerEl.querySelector("#lib-map-tooltip");
    if (this._stageEl && this.onlineTiles === true) {
      this._stageEl.appendChild(buildOsmAttributionBadge());
    }
    this._bindMapEvents();
    this._updateViewport();
  }

  _bindMapEvents() {
    if (!this._stageEl) return;

    this.containerEl.querySelector("#btn-map-trips")?.addEventListener("click", () => {
      this.toggleTripsPanel();
    });
    this.containerEl.querySelector("#btn-map-trips-clear")?.addEventListener("click", () => {
      this.activeTripId = null;
      this.activeDayNum = null;
      this.render();
    });
    this.containerEl.querySelector("#btn-map-trip-grid")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const active = this._getActiveTrip();
      if (!active || typeof this.onOpenTripInGrid !== "function") return;
      this.onOpenTripInGrid({
        tripId: active.trip_id,
        title: String(active.title || "Trip"),
        startDate: String(active.start_date || ""),
        endDate: String(active.end_date || active.start_date || ""),
        photoCount: Number(active.photo_count || 0),
        dayNumber: null,
      });
    });
    this.containerEl.querySelectorAll("[data-trip-day-grid]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const active = this._getActiveTrip();
        if (!active || typeof this.onOpenTripInGrid !== "function") return;
        const dayNum = Number(btn.getAttribute("data-trip-day-grid") || 0);
        const ch = (active.chapters || []).find((c) => Number(c.day_number) === dayNum);
        const dayDate = String(ch?.date || active.start_date || "");
        this.onOpenTripInGrid({
          tripId: active.trip_id,
          title: String(ch?.title || active.title || "Trip Day"),
          startDate: dayDate,
          endDate: dayDate,
          photoCount: Number(ch?.photo_count || 0),
          dayNumber: dayNum || null,
        });
      });
    });
    this.containerEl.querySelector("#btn-map-trip-export")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      await this.openStoryPreview();
    });
    this.containerEl.querySelector("#btn-map-trip-photobook")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const active = this._getActiveTrip();
      const paths = this._getTripHighlightPaths(active);
      if (!paths.length) {
        this.showToast("No highlight photos available for Photobook.", "warning");
        return;
      }
      if (typeof this.onOpenPhotobook === "function") {
        this.onOpenPhotobook(paths);
      }
    });
    this.containerEl.querySelector("#btn-map-trip-proofing")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      await this.openTripInProofing();
    });
    this.containerEl.querySelector("#btn-map-trip-gpx")?.addEventListener("click", (e) => {
      e.stopPropagation();
      const active = this._getActiveTrip();
      const paths = this._getTripAllPaths(active);
      if (!paths.length) {
        this.showToast("No photos found in this trip for GPS/GPX tagging.", "warning");
        return;
      }
      if (typeof this.onOpenGpsAssign === "function") {
        this.onOpenGpsAssign(paths);
      }
    });
    this.containerEl.querySelector("#btn-map-proofing-open")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (this.lastProofingSession?.relUrl) {
        window.open(this.lastProofingSession.relUrl, "_blank", "noopener,noreferrer");
      }
    });
    this.containerEl.querySelector("#btn-map-proofing-qr")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (this.lastProofingSession) {
        this.lastProofingSession.showQr = !this.lastProofingSession.showQr;
        this.render();
      }
    });
    this.containerEl.querySelector("#btn-map-proofing-copy")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.lastProofingSession?.url) return;
      try {
        await navigator.clipboard.writeText(this.lastProofingSession.url);
        this.showToast("Proofing link copied to clipboard.", "success");
      } catch {
        this.showToast(this.lastProofingSession.url, "info");
      }
    });
    this.containerEl.querySelector("#btn-pv-story-close")?.addEventListener("click", () => {
      this.closeStoryPreview();
    });
    this.containerEl.querySelector("#btn-pv-story-cancel")?.addEventListener("click", () => {
      this.closeStoryPreview();
    });
    this.containerEl.querySelector("#trip-story-preview-modal")?.addEventListener("click", (e) => {
      if (e.target.id === "trip-story-preview-modal") {
        this.closeStoryPreview();
      }
    });
    this.containerEl.querySelector("#select-pv-story-dim")?.addEventListener("change", (e) => {
      this.storyPreviewMaxDim = Number(e.target.value || 960);
    });
    this.containerEl.querySelector("#select-pv-story-perday")?.addEventListener("change", async (e) => {
      this.storyPreviewPerDay = Number(e.target.value || 6);
      const curTitle = this.containerEl.querySelector("#input-pv-story-title")?.value;
      await this.openStoryPreview();
      if (curTitle && this.storyPreview) {
        this.storyPreview.title = curTitle;
        this.render();
      }
    });
    this.containerEl.querySelector("#btn-pv-story-export")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.activeTripId || this.storyExporting || typeof this.apiFetch !== "function") return;
      const customTitle = String(
        this.containerEl.querySelector("#input-pv-story-title")?.value || this.storyPreview?.title || ""
      ).trim();
      this.storyExporting = true;
      this.render();
      try {
        const res = await this.apiFetch("/api/library/trips/export-story", {
          method: "POST",
          body: {
            trip_id: this.activeTripId,
            title: customTitle,
            max_dim: this.storyPreviewMaxDim,
            max_photos_per_day: this.storyPreviewPerDay,
          },
        });
        this.lastExportedStory = res?.path
          ? { path: String(res.path), filename: String(res.filename || "story.html") }
          : null;
        this.showToast(`Travel Story exported: ${res?.filename || "story.html"} (${res?.photo_count || 0} highlights)`, "success");
      } catch (err) {
        this.showToast(`Travel Story export failed: ${err?.message || err}`, "error");
      } finally {
        this.storyExporting = false;
        this.render();
      }
    });
    this.containerEl.querySelector("#btn-pv-story-open")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.lastExportedStory?.path || typeof this.apiFetch !== "function") return;
      try {
        await this.apiFetch("/api/actions/open", {
          method: "POST",
          body: { path: this.lastExportedStory.path, target: "file" },
        });
      } catch (err) {
        this.showToast(`Could not open story: ${err?.message || err}`, "error");
      }
    });
    this.containerEl.querySelector("#btn-pv-story-folder")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.lastExportedStory?.path || typeof this.apiFetch !== "function") return;
      try {
        await this.apiFetch("/api/actions/open", {
          method: "POST",
          body: { path: this.lastExportedStory.path, target: "folder" },
        });
      } catch (err) {
        this.showToast(`Could not open folder: ${err?.message || err}`, "error");
      }
    });
    this.containerEl.querySelector("#btn-map-story-open")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.lastExportedStory?.path || typeof this.apiFetch !== "function") return;
      try {
        await this.apiFetch("/api/actions/open", {
          method: "POST",
          body: { path: this.lastExportedStory.path, target: "file" },
        });
      } catch (err) {
        this.showToast(`Could not open story: ${err?.message || err}`, "error");
      }
    });
    this.containerEl.querySelector("#btn-map-story-folder")?.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!this.lastExportedStory?.path || typeof this.apiFetch !== "function") return;
      try {
        await this.apiFetch("/api/actions/open", {
          method: "POST",
          body: { path: this.lastExportedStory.path, target: "folder" },
        });
      } catch (err) {
        this.showToast(`Could not open folder: ${err?.message || err}`, "error");
      }
    });
    this.containerEl.querySelectorAll("[data-trip-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        this.activeTripId = btn.dataset.tripId || null;
        this.activeDayNum = null;
        this.render();
        const active = this._getActiveTrip();
        if (active?.route_points?.length) {
          this._fitRoutePoints(active.route_points);
        }
      });
    });
    this.containerEl.querySelectorAll("[data-trip-day]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const dayNum = Number(btn.dataset.tripDay || 0);
        this.activeDayNum = dayNum || null;
        const active = this._getActiveTrip();
        const dayPts = (active?.route_points || []).filter((p) => p.day === dayNum);
        this.render();
        if (dayPts.length) {
          this._fitRoutePoints(dayPts);
        }
      });
    });
    this.containerEl.querySelector("#select-map-mode")?.addEventListener("change", (e) => {
      this.setMapMode(e.target.value);
    });
    this.containerEl.querySelector("#btn-map-download-offline")?.addEventListener("click", () => {
      this.downloadOfflineGeojson();
    });
    this.containerEl.querySelector("#btn-map-zoom-in")?.addEventListener("click", () => this.zoomDelta(1.0));
    this.containerEl.querySelector("#btn-map-zoom-out")?.addEventListener("click", () => this.zoomDelta(-1.0));
    this.containerEl.querySelector("#btn-map-reset")?.addEventListener("click", () => this.resetView());

    this._stageEl.addEventListener(
      "wheel",
      (e) => {
        if (e.target.closest(".map-trips-drawer, .trip-story-modal-backdrop")) return;
        e.preventDefault();
        this.zoomDelta(e.deltaY < 0 ? 0.55 : -0.55, e.clientX, e.clientY);
      },
      { passive: false }
    );

    this._stageEl.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest(".map-pin-btn, .map-trips-drawer, .trip-story-modal-backdrop, .map-osm-attribution")) return;
      this.dragging = true;
      this.dragMoved = false;
      this.dragStartClientX = e.clientX;
      this.dragStartClientY = e.clientY;
      this.dragStartCenterX = this.centerX;
      this.dragStartCenterY = this.centerY;
      this._stageEl.classList.add("is-dragging");
      this._hideTooltip();
    });

    window.removeEventListener("mousemove", this._onWindowMove);
    window.removeEventListener("mouseup", this._onWindowUp);
    window.removeEventListener("resize", this._onWindowResize);
    window.addEventListener("mousemove", this._onWindowMove);
    window.addEventListener("mouseup", this._onWindowUp);
    window.addEventListener("resize", this._onWindowResize);

    this._bindPinEvents(this._stageEl.querySelector(".map-pins-layer"));
  }

  destroy() {
    clearTimeout(this.zoomDebounceTimer);
    clearTimeout(this._staleTileTimer);
    if (this._dragRafId) {
      window.cancelAnimationFrame(this._dragRafId);
      this._dragRafId = 0;
    }
    if (this._resizeRafId) {
      window.cancelAnimationFrame(this._resizeRafId);
      this._resizeRafId = 0;
    }
    if (this._resizeObserver) {
      this._resizeObserver.disconnect();
      this._resizeObserver = null;
    }
    window.removeEventListener("mousemove", this._onWindowMove);
    window.removeEventListener("mouseup", this._onWindowUp);
    window.removeEventListener("resize", this._onWindowResize);
  }
}
