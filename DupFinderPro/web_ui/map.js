/**
 * DupFinder Pro v9.3.0 (Phase 5a) — Web-Mercator Offline Natural Earth Vector Map + Opt-in Same-Origin Street Tiles
 * Zero-Build Vanilla ES Module — Zero external URLs, strict CSP compliant (zero inline event handlers).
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

export class WorldMapView {
  constructor(containerEl, options = {}) {
    this.containerEl = containerEl;
    this.apiFetch = options.apiFetch;
    this.showToast = options.showToast || (() => {});
    this.onSelectRegion = options.onSelectRegion || null;
    this.onSpotTimeTravel = options.onSpotTimeTravel || null;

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
      this._updateViewport();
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
  }

  _apiZoomLevel() {
    return clamp(Math.round(this.zoom), 1, 16);
  }

  async load({ rootId = null, rootIds = null, includeOffline = true } = {}) {
    this.rootId = rootId;
    this.rootIds = Array.isArray(rootIds)
      ? rootIds.map((r) => String(r)).filter(Boolean)
      : (rootId !== null && rootId !== undefined ? [String(rootId)] : []);
    this.includeOffline = Boolean(includeOffline);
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
      this.render();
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

      const txMin = Math.floor(-originX / tilePx) - 1;
      const txMax = Math.ceil((stageW - originX) / tilePx);
      const tyMin = Math.max(0, Math.floor(-originY / tilePx) - 1);
      const tyMax = Math.min(numTiles - 1, Math.ceil((stageH - originY) / tilePx));

      const style = encodeURIComponent(this.tileStyle || "dark");
      const wantedKeys = new Set();
      const existingByKey = new Map();
      tilesLayer.querySelectorAll("img.map-tile-img").forEach((img) => {
        existingByKey.set(img.dataset.tileKey, img);
      });

      const frag = document.createDocumentFragment();
      const sizeCss = `${Math.ceil(tilePx) + 1}px`;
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
        <div class="map-pins-layer">${pinsHtml}</div>
        <div class="map-tooltip hidden" id="lib-map-tooltip" aria-hidden="true"></div>
      </div>
    `;

    this._stageEl = this.containerEl.querySelector(".lib-map-stage");
    this.tooltipEl = this.containerEl.querySelector("#lib-map-tooltip");
    this._bindMapEvents();
    this._updateViewport();
  }

  _bindMapEvents() {
    if (!this._stageEl) return;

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
        e.preventDefault();
        this.zoomDelta(e.deltaY < 0 ? 0.55 : -0.55, e.clientX, e.clientY);
      },
      { passive: false }
    );

    this._stageEl.addEventListener("mousedown", (e) => {
      if (e.button !== 0 || e.target.closest(".map-pin-btn")) return;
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
}
