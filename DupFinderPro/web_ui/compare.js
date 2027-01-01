/**
 * Interactive Visual, Video & Audio Compare Inspector (v8.0.1)
 * Features: Side-by-Side, Wipe Slider, Pixel-Diff, Focus Peaking, 1:1 Pixel Loupe, RGB Histogram & Exposure Check, Video Frame/Play Toggle, Synchronized 1x-8x Zoom & Pan, Audio A/B Player, Metadata + EXIF/GPS Diff
 */

export const AUDIO_EXTS = new Set(["MP3", "FLAC", "WAV", "M4A", "AAC", "OGG", "OPUS", "WMA", "ALAC", "AIFF", "AIF"]);
export const VIDEO_EXTS = new Set(["MP4", "MKV", "AVI", "MOV", "WMV", "WEBM", "M4V", "FLV"]);

export function isAudioMeta(meta) {
  if (!meta) return false;
  if (
    typeof meta.bitrate === "number" ||
    typeof meta.sample_rate === "number" ||
    Boolean(meta.codec) ||
    typeof meta.lossless === "boolean"
  ) {
    return true;
  }
  const ext = String(meta.name || meta.path || "").split(".").pop().toUpperCase();
  return AUDIO_EXTS.has(ext);
}

export function isVideoMeta(meta) {
  if (!meta || isAudioMeta(meta)) return false;
  const ext = String(meta.name || meta.path || "").split(".").pop().toUpperCase();
  return VIDEO_EXTS.has(ext);
}

export function splitFilenameStemExt(filename) {
  const name = String(filename || "");
  const dotIdx = name.lastIndexOf(".");
  if (dotIdx <= 0) {
    return { stem: name, ext: "" };
  }
  return { stem: name.slice(0, dotIdx), ext: name.slice(dotIdx) };
}

export function formatBitrate(kbps) {
  const n = Number(kbps);
  if (!Number.isFinite(n) || n <= 0) return "—";
  return `${Math.round(n)} kbps`;
}

export function formatSampleRate(hz) {
  const n = Number(hz);
  if (!Number.isFinite(n) || n <= 0) return "—";
  const khz = n / 1000;
  return `${Number.isInteger(khz) ? khz.toFixed(0) : khz.toFixed(1)} kHz`;
}

function formatAudioCodec(meta) {
  const ext = String(meta?.name || "").split(".").pop() || "";
  const raw = String(meta?.codec || ext || "").trim().toUpperCase();
  if (!raw) return "—";
  return meta?.lossless ? `${raw} · Lossless` : raw;
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function formatBytes(bytes) {
  const n = Number(bytes) || 0;
  if (n < 1024) return `${n} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let val = n / 1024;
  let u = 0;
  while (val >= 1024 && u < units.length - 1) {
    val /= 1024;
    u++;
  }
  return `${val.toFixed(val >= 100 ? 0 : val >= 10 ? 1 : 2)} ${units[u]}`;
}

export function formatDuration(seconds) {
  const s = Number(seconds);
  if (!Number.isFinite(s) || s < 0) return "—";
  const total = Math.round(s);
  const hrs = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const mm = String(mins).padStart(2, "0");
  const ss = String(secs).padStart(2, "0");
  return hrs > 0 ? `${hrs}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function formatDate(mtime) {
  if (!mtime) return "—";
  try {
    const d = new Date(mtime * 1000);
    return d.toLocaleString(undefined, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "—";
  }
}

function formatRes(res) {
  if (Array.isArray(res) && res.length === 2 && res[0] && res[1]) {
    return `${res[0]}×${res[1]}`;
  }
  return "—";
}

function resPixels(res) {
  if (Array.isArray(res) && res.length === 2 && res[0] && res[1]) {
    return res[0] * res[1];
  }
  return 0;
}

function formatQuality(meta) {
  if (typeof meta?.quality_score !== "number") return "—";
  const q = Math.round(meta.quality_score);
  if (typeof meta?.sharpness === "number") {
    return `${q}/100 (S:${Math.round(meta.sharpness)})`;
  }
  return `${q}/100`;
}

function formatExposureSummary(exif) {
  if (!exif || !exif.has_exif) return "—";
  const parts = [];
  if (exif.exposure) parts.push(String(exif.exposure));
  if (exif.fnumber) parts.push(String(exif.fnumber));
  if (exif.iso) parts.push(`ISO ${exif.iso}`);
  if (exif.focal_length) parts.push(String(exif.focal_length));
  return parts.length ? parts.join(" · ") : "—";
}

function hasValidGps(exif) {
  return (
    typeof exif?.gps_lat === "number" &&
    Number.isFinite(exif.gps_lat) &&
    typeof exif?.gps_lon === "number" &&
    Number.isFinite(exif.gps_lon)
  );
}

function formatGpsCell(exif) {
  if (!hasValidGps(exif)) return "—";
  const lat = exif.gps_lat;
  const lon = exif.gps_lon;
  const latStr = encodeURIComponent(lat.toFixed(6));
  const lonStr = encodeURIComponent(lon.toFixed(6));
  const coords = `${lat.toFixed(4)}, ${lon.toFixed(4)}`;
  const place = typeof exif?.gps_place === "string" ? exif.gps_place.trim() : "";
  const url = `https://www.openstreetmap.org/?mlat=${latStr}&mlon=${lonStr}#map=15/${latStr}/${lonStr}`;
  const locationHtml = place
    ? `<span class="exif-gps-place" title="${escapeHtml(coords)}">${escapeHtml(place)}</span>`
    : `<span class="exif-gps-coords">${escapeHtml(coords)}</span>`;
  return `<span class="exif-gps-cell">${locationHtml} <a class="exif-map-link" href="${url}" target="_blank" rel="noopener noreferrer" title="Open GPS location in OpenStreetMap (${escapeHtml(coords)})">Open Map &#8599;</a></span>`;
}

export function resolveDevelopInfo(meta, exif = null) {
  const lrEdited = Boolean(exif?.lr_edited ?? meta?.lr_edited);
  const xmpEdited = Boolean(exif?.xmp_edited ?? meta?.xmp_edited);
  const isEdited = lrEdited || xmpEdited;

  const rawSource = String(exif?.edit_source || meta?.edit_source || "").trim();
  const providerRaw = String(
    exif?.catalog_provider ??
      exif?.catalog_source ??
      meta?.catalog_provider ??
      meta?.catalog_source ??
      ""
  )
    .trim()
    .toLowerCase();

  const isDarktable = providerRaw === "darktable" || /darktable/i.test(rawSource);
  const isDigikam = providerRaw === "digikam" || /digikam/i.test(rawSource);
  const isLightroom = providerRaw === "lightroom" || /lightroom/i.test(rawSource);
  const isRawTherapee = /rawtherapee|\.pp3/i.test(rawSource);
  const isArt = /\bart\b|\.arp/i.test(rawSource);

  let label = "";
  let editSource = rawSource;
  let variantClass = "";

  if (lrEdited) {
    label = isDarktable ? "DT Edited" : isDigikam ? "DK Edited" : "LR Edited";
    if (!editSource) {
      editSource = isDarktable
        ? "darktable History"
        : isDigikam
          ? "digiKam History"
          : "Edited in Lightroom Catalog";
    }
    variantClass = "is-lr-edited";
  } else if (xmpEdited) {
    if (isDarktable) {
      label = "DT Edited";
      if (!editSource) editSource = "darktable XMP";
    } else if (isDigikam) {
      label = "DK Edited";
      if (!editSource) editSource = "digiKam XMP";
    } else if (isRawTherapee) {
      label = "RT Edited";
      if (!editSource) editSource = "RawTherapee (.pp3)";
    } else if (isArt) {
      label = "ART Edited";
      if (!editSource) editSource = "ART (.arp)";
    } else if (isLightroom) {
      label = "LR Edited";
      if (!editSource) editSource = "Lightroom XMP";
    } else {
      label = "XMP Edited";
      if (!editSource) editSource = "XMP Develop";
    }
    variantClass = "is-xmp-edited";
  }

  const lrPickRaw = exif?.lr_pick !== undefined ? exif.lr_pick : meta?.lr_pick;
  const isPick = Number(lrPickRaw) === 1;

  const rawRating =
    typeof exif?.lr_rating === "number" && exif.lr_rating > 0
      ? exif.lr_rating
      : typeof meta?.lr_rating === "number" && meta.lr_rating > 0
        ? meta.lr_rating
        : typeof exif?.xmp_rating === "number" && exif.xmp_rating > 0
          ? exif.xmp_rating
          : typeof meta?.xmp_rating === "number" && meta.xmp_rating > 0
            ? meta.xmp_rating
            : 0;
  const rating = rawRating > 0 ? Math.min(5, Math.max(1, Math.round(rawRating))) : 0;

  return {
    isEdited,
    lrEdited,
    xmpEdited,
    isDarktable,
    isDigikam,
    isRawTherapee,
    isArt,
    isPick,
    rating,
    label,
    editSource,
    variantClass,
    providerLabel: isDarktable ? "DT" : "LR",
  };
}

function renderCompareEditPillHtml(meta, exif = null) {
  const info = resolveDevelopInfo(meta, exif);
  if (!info.isEdited) return "";
  const cls =
    info.variantClass === "is-xmp-edited"
      ? "pill pill-lr is-lr-edited is-xmp-edited"
      : "pill pill-lr is-lr-edited";
  return `<span class="${cls}" title="${escapeHtml(info.editSource)}">${escapeHtml(info.label)}</span>`;
}

function formatCompareDevelopCell(meta, exif = null) {
  const info = resolveDevelopInfo(meta, exif);
  if (info.isEdited) {
    let text = info.label;
    if (info.rating > 0 || info.isPick) {
      const parts = [info.label];
      if (info.rating > 0) parts.push(`${info.rating}★`);
      if (info.isPick) parts.push("Pick");
      text = parts.join(" · ");
    } else if (info.editSource) {
      text = `${info.label} (${info.editSource})`;
    }
    return {
      text,
      title: info.editSource || info.label,
      isEdited: true,
    };
  }
  return {
    text: info.isPick ? "Unedited · Pick" : "Unedited",
    title: "",
    isEdited: false,
  };
}

export function computeEyeFocusPoint(face) {
  let cx;
  let cy;
  if (
    Array.isArray(face?.left_eye) &&
    face.left_eye.length >= 2 &&
    Array.isArray(face?.right_eye) &&
    face.right_eye.length >= 2 &&
    Number.isFinite(Number(face.left_eye[0])) &&
    Number.isFinite(Number(face.left_eye[1])) &&
    Number.isFinite(Number(face.right_eye[0])) &&
    Number.isFinite(Number(face.right_eye[1]))
  ) {
    cx = (Number(face.left_eye[0]) + Number(face.right_eye[0])) / 2;
    cy = (Number(face.left_eye[1]) + Number(face.right_eye[1])) / 2;
  } else {
    const fx = Number(face?.x) || 0;
    const fy = Number(face?.y) || 0;
    const fw = Number(face?.w) || 0;
    const fh = Number(face?.h) || 0;
    cx = fx + fw * 0.5;
    cy = fy + fh * 0.38;
  }
  return {
    cx: Math.max(0, Math.min(1, cx)),
    cy: Math.max(0, Math.min(1, cy)),
  };
}

export function drawFaceOverlayOnCanvas(canvas, img, faces) {
  if (!canvas || !img || !img.naturalWidth || !img.naturalHeight) return;
  const maxDim = 1200;
  const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
  const w = Math.max(2, Math.round(img.naturalWidth * scale));
  const h = Math.max(2, Math.round(img.naturalHeight * scale));
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, w, h);

  if (!Array.isArray(faces) || !faces.length) return;

  const baseStroke = Math.max(2, Math.round(Math.min(w, h) * 0.004));
  const fontSize = Math.max(13, Math.round(Math.min(w, h) * 0.024));
  ctx.font = `600 ${fontSize}px system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif`;
  ctx.textBaseline = "middle";

  for (const face of faces) {
    if (!face || typeof face !== "object") continue;
    const fx = Math.max(0, Math.min(1, Number(face.x) || 0)) * w;
    const fy = Math.max(0, Math.min(1, Number(face.y) || 0)) * h;
    const fw = Math.max(0, Math.min(1, Number(face.w) || 0)) * w;
    const fh = Math.max(0, Math.min(1, Number(face.h) || 0)) * h;
    const isClosed = Boolean(face.eyes_closed);
    const strokeColor = isClosed ? "#ef4444" : "#22c55e";

    ctx.save();
    ctx.strokeStyle = strokeColor;
    ctx.lineWidth = baseStroke;
    ctx.strokeRect(fx, fy, fw, fh);

    const eyeR = Math.max(2.5, baseStroke * 1.1);
    for (const eyeKey of ["left_eye", "right_eye"]) {
      const pt = face[eyeKey];
      if (Array.isArray(pt) && pt.length >= 2 && Number.isFinite(Number(pt[0])) && Number.isFinite(Number(pt[1]))) {
        const ex = Math.max(0, Math.min(1, Number(pt[0]))) * w;
        const ey = Math.max(0, Math.min(1, Number(pt[1]))) * h;
        ctx.beginPath();
        ctx.arc(ex, ey, eyeR, 0, Math.PI * 2);
        ctx.fillStyle = strokeColor;
        ctx.fill();
      }
    }

    const parts = [];
    if (typeof face.ear === "number" && Number.isFinite(face.ear)) {
      parts.push(`EAR ${face.ear.toFixed(2)}`);
    }
    if (typeof face.eye_sharpness === "number" && Number.isFinite(face.eye_sharpness)) {
      parts.push(`S ${Math.round(face.eye_sharpness)}`);
    }
    if (parts.length) {
      const label = parts.join(" \u00b7 ");
      const padX = Math.round(fontSize * 0.45);
      const pillH = Math.round(fontSize * 1.45);
      const textW = ctx.measureText(label).width;
      const pillW = Math.ceil(textW + padX * 2);
      const pillX = Math.max(2, Math.min(w - pillW - 2, fx));
      const pillY = fy - pillH - 3 >= 2 ? fy - pillH - 3 : Math.min(h - pillH - 2, fy + 3);

      ctx.fillStyle = isClosed ? "rgba(185, 28, 28, 0.88)" : "rgba(15, 23, 42, 0.84)";
      ctx.fillRect(pillX, pillY, pillW, pillH);
      ctx.strokeStyle = strokeColor;
      ctx.lineWidth = Math.max(1, Math.round(baseStroke * 0.5));
      ctx.strokeRect(pillX, pillY, pillW, pillH);
      ctx.fillStyle = "#ffffff";
      ctx.fillText(label, pillX + padX, pillY + pillH / 2);
    }
    ctx.restore();
  }
}

export const COMPOSITION_MODES = ["off", "thirds", "golden", "crosshair"];
export const COMPOSITION_LABELS = {
  off: "Grid",
  thirds: "3×3",
  golden: "φ",
  crosshair: "+",
};

export const PEAKING_COLOR_PALETTE = {
  green: [34, 197, 94],
  red: [239, 68, 68],
  yellow: [250, 204, 21],
  cyan: [6, 182, 212],
};

export function renderCompositionGrid(svgEl, mode) {
  if (!svgEl) return;
  const m = COMPOSITION_MODES.includes(mode) ? mode : "off";
  if (m === "off") {
    svgEl.classList.add("hidden");
    svgEl.innerHTML = "";
    return;
  }
  svgEl.classList.remove("hidden");
  if (m === "thirds") {
    const a = "33.333";
    const b = "66.667";
    svgEl.innerHTML = `
      <line class="comp-grid-line" x1="${a}" y1="0" x2="${a}" y2="100" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="${b}" y1="0" x2="${b}" y2="100" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="0" y1="${a}" x2="100" y2="${a}" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="0" y1="${b}" x2="100" y2="${b}" vector-effect="non-scaling-stroke" />
      <circle class="comp-grid-node" cx="${a}" cy="${a}" r="1.2" vector-effect="non-scaling-stroke" />
      <circle class="comp-grid-node" cx="${b}" cy="${a}" r="1.2" vector-effect="non-scaling-stroke" />
      <circle class="comp-grid-node" cx="${a}" cy="${b}" r="1.2" vector-effect="non-scaling-stroke" />
      <circle class="comp-grid-node" cx="${b}" cy="${b}" r="1.2" vector-effect="non-scaling-stroke" />
    `;
  } else if (m === "golden") {
    const a = "38.197";
    const b = "61.803";
    svgEl.innerHTML = `
      <line class="comp-grid-line is-golden" x1="${a}" y1="0" x2="${a}" y2="100" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line is-golden" x1="${b}" y1="0" x2="${b}" y2="100" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line is-golden" x1="0" y1="${a}" x2="100" y2="${a}" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line is-golden" x1="0" y1="${b}" x2="100" y2="${b}" vector-effect="non-scaling-stroke" />
    `;
  } else {
    svgEl.innerHTML = `
      <line class="comp-grid-line" x1="50" y1="0" x2="50" y2="100" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="0" y1="50" x2="100" y2="50" vector-effect="non-scaling-stroke" />
      <circle class="comp-grid-node" cx="50" cy="50" r="3.5" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="25" y1="48" x2="25" y2="52" vector-effect="non-scaling-stroke" />
      <line class="comp-grid-line" x1="75" y1="48" x2="75" y2="52" vector-effect="non-scaling-stroke" />
    `;
  }
}

export function renderClippingBlinkies(
  img,
  canvas,
  { highThreshold = 253, lowThreshold = 2, maxDim = 640 } = {}
) {
  if (!img || !img.naturalWidth || !img.naturalHeight || !canvas) {
    return { highPct: 0, lowPct: 0 };
  }
  const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
  const w = Math.max(2, Math.round(img.naturalWidth * scale));
  const h = Math.max(2, Math.round(img.naturalHeight * scale));

  const off = document.createElement("canvas");
  off.width = w;
  off.height = h;
  const offCtx = off.getContext("2d", { willReadFrequently: true });
  if (!offCtx) return { highPct: 0, lowPct: 0 };

  let data;
  try {
    offCtx.drawImage(img, 0, 0, w, h);
    data = offCtx.getImageData(0, 0, w, h).data;
  } catch {
    return { highPct: 0, lowPct: 0 };
  }

  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext("2d");
  if (!ctx) return { highPct: 0, lowPct: 0 };
  const outImg = ctx.createImageData(w, h);
  const out = outImg.data;
  const hi = Math.max(240, Math.min(255, Number(highThreshold) || 253));
  const lo = Math.max(0, Math.min(15, Number(lowThreshold) || 2));

  let highCount = 0;
  let lowCount = 0;
  const totalPx = w * h;

  for (let i = 0; i < data.length; i += 4) {
    const r = data[i];
    const g = data[i + 1];
    const b = data[i + 2];
    if (r >= hi && g >= hi && b >= hi) {
      out[i] = 239;     // #ef4444 (Clipped Highlights Red)
      out[i + 1] = 68;
      out[i + 2] = 68;
      out[i + 3] = 215;
      highCount++;
    } else if (r <= lo && g <= lo && b <= lo) {
      out[i] = 59;      // #3b82f6 (Crushed Shadows Blue)
      out[i + 1] = 130;
      out[i + 2] = 246;
      out[i + 3] = 215;
      lowCount++;
    }
  }

  ctx.putImageData(outImg, 0, 0);
  return {
    highPct: totalPx > 0 ? (highCount / totalPx) * 100 : 0,
    lowPct: totalPx > 0 ? (lowCount / totalPx) * 100 : 0,
  };
}

export function renderProHistogram(img, canvas, badge = null) {
  if (!img || !img.naturalWidth || !img.naturalHeight || !canvas) return false;

  const maxDim = 384;
  const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
  const w = Math.max(1, Math.round(img.naturalWidth * scale));
  const h = Math.max(1, Math.round(img.naturalHeight * scale));

  const off = document.createElement("canvas");
  off.width = w;
  off.height = h;
  const offCtx = off.getContext("2d", { willReadFrequently: true });
  if (!offCtx) return false;

  let data;
  try {
    offCtx.drawImage(img, 0, 0, w, h);
    data = offCtx.getImageData(0, 0, w, h).data;
  } catch {
    if (badge) badge.textContent = "Unavailable";
    return false;
  }

  const rBins = new Uint32Array(256);
  const gBins = new Uint32Array(256);
  const bBins = new Uint32Array(256);
  const lBins = new Uint32Array(256);
  const totalPixels = w * h;
  let clippedHighlights = 0;
  let crushedShadows = 0;

  for (let i = 0; i < data.length; i += 4) {
    const r = data[i];
    const g = data[i + 1];
    const b = data[i + 2];
    rBins[r]++;
    gBins[g]++;
    bBins[b]++;
    // Rec.709 perceptual luminance
    const lum = Math.min(255, Math.max(0, Math.round(0.2126 * r + 0.7152 * g + 0.0722 * b)));
    lBins[lum]++;
    if (lum >= 252) clippedHighlights++;
    else if (lum <= 3) crushedShadows++;
  }

  // Gentle 3-tap [0.25, 0.5, 0.25] smoothing to eliminate 8-bit comb artifacts
  const smooth = (src) => {
    const out = new Float32Array(256);
    out[0] = src[0];
    out[255] = src[255];
    for (let i = 1; i < 255; i++) {
      out[i] = 0.25 * src[i - 1] + 0.5 * src[i] + 0.25 * src[i + 1];
    }
    return out;
  };
  const rSm = smooth(rBins);
  const gSm = smooth(gBins);
  const bSm = smooth(bBins);
  const lSm = smooth(lBins);

  // Inner-range peak normalization (bins 2..253) so clipped blacks/whites never flatten midtones
  let maxBin = 0;
  for (let i = 2; i <= 253; i++) {
    if (rSm[i] > maxBin) maxBin = rSm[i];
    if (gSm[i] > maxBin) maxBin = gSm[i];
    if (bSm[i] > maxBin) maxBin = bSm[i];
    if (lSm[i] > maxBin) maxBin = lSm[i];
  }
  if (maxBin <= 0) {
    for (let i = 0; i < 256; i++) {
      if (rSm[i] > maxBin) maxBin = rSm[i];
      if (gSm[i] > maxBin) maxBin = gSm[i];
      if (bSm[i] > maxBin) maxBin = bSm[i];
      if (lSm[i] > maxBin) maxBin = lSm[i];
    }
  }
  if (maxBin <= 0) maxBin = 1;
  // Mild headroom (1.06x) so peaks breathe cleanly below the top edge
  const normMax = maxBin * 1.06;

  // HiDPI canvas sizing for razor-sharp curves on 125%-200% Windows scaling
  const dpr = Math.min(2, Math.max(1, window.devicePixelRatio || 1));
  const cssW = Math.max(160, Math.round(canvas.clientWidth || 256));
  const cssH = Math.max(56, Math.round(canvas.clientHeight || 84));
  const targetW = Math.round(cssW * dpr);
  const targetH = Math.round(cssH * dpr);
  if (canvas.width !== targetW || canvas.height !== targetH) {
    canvas.width = targetW;
    canvas.height = targetH;
  }

  const ctx = canvas.getContext("2d");
  if (!ctx) return false;
  ctx.save();
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, cssW, cssH);

  // 5 Lightroom-style exposure zone dividers (Blacks | Shadows | Exposure | Highlights | Whites)
  ctx.strokeStyle = "rgba(148, 163, 184, 0.14)";
  ctx.lineWidth = 1;
  for (let z = 1; z < 5; z++) {
    const x = Math.round((cssW * z) / 5) + 0.5;
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, cssH);
    ctx.stroke();
  }

  const drawCurve = (bins, fillStyle, strokeStyle, lineWidth = 1) => {
    ctx.beginPath();
    ctx.moveTo(0, cssH);
    for (let i = 0; i < 256; i++) {
      const x = (i / 255) * cssW;
      const frac = Math.min(1, bins[i] / normMax);
      const y = cssH - frac * (cssH - 4);
      ctx.lineTo(x, y);
    }
    ctx.lineTo(cssW, cssH);
    ctx.closePath();
    if (fillStyle) {
      ctx.fillStyle = fillStyle;
      ctx.fill();
    }
    if (strokeStyle) {
      ctx.strokeStyle = strokeStyle;
      ctx.lineWidth = lineWidth;
      ctx.stroke();
    }
  };

  // Subtle Rec.709 luminance backdrop
  drawCurve(lSm, "rgba(226, 232, 240, 0.14)", null);

  // Screen-blended RGB channels (natural color mixing without harsh white blowout)
  ctx.save();
  ctx.globalCompositeOperation = "screen";
  drawCurve(rSm, "rgba(239, 68, 68, 0.36)", "rgba(248, 113, 113, 0.82)", 1);
  drawCurve(gSm, "rgba(16, 185, 129, 0.34)", "rgba(52, 211, 153, 0.82)", 1);
  drawCurve(bSm, "rgba(59, 130, 246, 0.38)", "rgba(96, 165, 250, 0.85)", 1);
  ctx.restore();

  // Crisp luminance outline on top
  drawCurve(lSm, null, "rgba(248, 250, 252, 0.55)", 1);

  const hiPct = totalPixels > 0 ? clippedHighlights / totalPixels : 0;
  const loPct = totalPixels > 0 ? crushedShadows / totalPixels : 0;

  // Corner clipping indicator triangles (top-left shadows, top-right highlights)
  if (loPct > 0.01) {
    ctx.fillStyle = loPct > 0.05 ? "rgba(59, 130, 246, 0.95)" : "rgba(59, 130, 246, 0.45)";
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(9, 0);
    ctx.lineTo(0, 9);
    ctx.closePath();
    ctx.fill();
  }
  if (hiPct > 0.01) {
    ctx.fillStyle = hiPct > 0.02 ? "rgba(239, 68, 68, 0.95)" : "rgba(245, 158, 11, 0.65)";
    ctx.beginPath();
    ctx.moveTo(cssW, 0);
    ctx.lineTo(cssW - 9, 0);
    ctx.lineTo(cssW, 9);
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();

  if (badge) {
    badge.classList.remove("is-clipped", "is-crushed", "is-balanced");
    if (hiPct > 0.02) {
      badge.textContent = `Clipped ${(hiPct * 100).toFixed(1)}%`;
      badge.classList.add("is-clipped");
      badge.title = `Highlights >= 252: ${(hiPct * 100).toFixed(1)}% · Shadows <= 3: ${(loPct * 100).toFixed(1)}%`;
    } else if (loPct > 0.05) {
      badge.textContent = `Crushed ${(loPct * 100).toFixed(1)}%`;
      badge.classList.add("is-crushed");
      badge.title = `Shadows <= 3: ${(loPct * 100).toFixed(1)}% · Highlights >= 252: ${(hiPct * 100).toFixed(1)}%`;
    } else {
      badge.textContent = "Balanced";
      badge.classList.add("is-balanced");
      badge.title = `Highlights ${(hiPct * 100).toFixed(1)}% · Shadows ${(loPct * 100).toFixed(1)}%`;
    }
  }
  return true;
}

export function formatAfBrandLabel(brand) {
  const raw = String(brand || "").trim();
  if (!raw) return "";
  const map = {
    sony: "Sony",
    canon: "Canon",
    nikon: "Nikon",
    fujifilm: "Fujifilm",
    fuji: "Fujifilm",
    olympus: "Olympus",
    om: "OM System",
    panasonic: "Panasonic",
    leica: "Leica",
    pentax: "Pentax",
    hasselblad: "Hasselblad",
    apple: "Apple",
  };
  const key = raw.toLowerCase();
  return map[key] || raw.charAt(0).toUpperCase() + raw.slice(1);
}

export function normalizeAfPoints(afPoints) {
  const list = Array.isArray(afPoints)
    ? afPoints
    : Array.isArray(afPoints?.af_points)
      ? afPoints.af_points
      : [];
  if (!list.length) return [];
  const out = [];
  for (const pt of list) {
    if (!pt || typeof pt !== "object") continue;
    const rawX = Number(pt.x);
    const rawY = Number(pt.y);
    if (!Number.isFinite(rawX) || !Number.isFinite(rawY)) continue;
    const rawW = Number(pt.w);
    const rawH = Number(pt.h);
    let x = rawX;
    let y = rawY;
    let w = Number.isFinite(rawW) && rawW > 0 ? rawW : 0;
    let h = Number.isFinite(rawH) && rawH > 0 ? rawH : 0;
    if (w <= 0 || h <= 0) {
      w = w > 0 ? w : 0.04;
      h = h > 0 ? h : 0.04;
      x = rawX - w / 2;
      y = rawY - h / 2;
    }
    x = Math.max(0, Math.min(1, x));
    y = Math.max(0, Math.min(1, y));
    w = Math.max(0.01, Math.min(1 - x, w));
    h = Math.max(0.01, Math.min(1 - y, h));
    out.push({
      x,
      y,
      w,
      h,
      selected: Boolean(pt.selected),
      label: typeof pt.label === "string" ? pt.label.trim() : "",
    });
  }
  return out;
}

export function pickPrimaryAfPoint(afPoints) {
  const list = normalizeAfPoints(afPoints);
  if (!list.length) return null;
  const selected = list.find((p) => p.selected) || list[0];
  return {
    ...selected,
    cx: Math.max(0, Math.min(1, selected.x + selected.w / 2)),
    cy: Math.max(0, Math.min(1, selected.y + selected.h / 2)),
  };
}

export function computeContainedImageRect(img) {
  if (!img || !img.naturalWidth || !img.naturalHeight) return null;
  const boxW = img.offsetWidth || img.clientWidth;
  const boxH = img.offsetHeight || img.clientHeight;
  if (!boxW || !boxH) return null;
  const fitScale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight);
  const drawW = img.naturalWidth * fitScale;
  const drawH = img.naturalHeight * fitScale;
  if (drawW <= 0 || drawH <= 0) return null;
  const left = img.offsetLeft + (boxW - drawW) / 2;
  const top = img.offsetTop + (boxH - drawH) / 2;
  return { left, top, width: drawW, height: drawH };
}

export function renderAfPointOverlay(overlayEl, img, afPointsOrData, visible = true) {
  if (!overlayEl) return false;
  const isObj = Boolean(afPointsOrData && !Array.isArray(afPointsOrData) && typeof afPointsOrData === "object");
  const rawPoints = isObj ? afPointsOrData.af_points : afPointsOrData;
  const points = normalizeAfPoints(rawPoints);
  if (!visible || !points.length) {
    overlayEl.classList.add("hidden");
    overlayEl.replaceChildren();
    return false;
  }
  const rect = computeContainedImageRect(img);
  if (!rect) {
    overlayEl.classList.add("hidden");
    return false;
  }
  overlayEl.style.left = `${rect.left}px`;
  overlayEl.style.top = `${rect.top}px`;
  overlayEl.style.width = `${rect.width}px`;
  overlayEl.style.height = `${rect.height}px`;

  const brandLabel = isObj ? formatAfBrandLabel(afPointsOrData.af_camera_brand) : "";
  const modeLabel = isObj && typeof afPointsOrData.af_mode === "string" ? afPointsOrData.af_mode.trim() : "";
  const summaryPrefix = [brandLabel, modeLabel].filter(Boolean).join(" · ");

  const frag = document.createDocumentFragment();
  for (const pt of points) {
    const box = document.createElement("div");
    box.className = pt.selected ? "af-point-box is-selected" : "af-point-box";
    box.style.left = `${(pt.x * 100).toFixed(3)}%`;
    box.style.top = `${(pt.y * 100).toFixed(3)}%`;
    box.style.width = `${(pt.w * 100).toFixed(3)}%`;
    box.style.height = `${(pt.h * 100).toFixed(3)}%`;
    const tipParts = [summaryPrefix, pt.label].filter(Boolean);
    if (tipParts.length) {
      box.title = tipParts.join(" · ");
    } else {
      box.title = pt.selected ? "Active AF Point" : "AF Point";
    }
    if (pt.selected && pt.label) {
      const lbl = document.createElement("span");
      lbl.className = "af-point-label";
      lbl.textContent = pt.label;
      box.appendChild(lbl);
    }
    frag.appendChild(box);
  }
  overlayEl.replaceChildren(frag);
  overlayEl.classList.remove("hidden");
  return true;
}

export class CompareInspector {
  constructor(bodyEl, modeControlEl, callbacks) {
    this.bodyEl = bodyEl;
    this.modeControlEl = modeControlEl;
    this.callbacks = callbacks;
    this.mode = "side-by-side";
    this.videoMode = "frame";
    this.wipePercent = 50;
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.currentMeta = null;
    this.metaA = null;
    this.metaB = null;
    this.currentSet = null;
    this.pathA = null;
    this.pathB = null;
    this.selectedPaths = new Set();
    this.exifCache = new Map();
    this.previewRev = 0;
    this.rawPreviewHeld = false;
    this._renderToken = 0;
    this.showHistogram = false;
    this.showPeaking = false;
    this.showFaceOverlay = false;
    this.showAfPoints = false;
    this.afPointsVisible = false;
    this.isOneToOne = false;
    this.eyeJumpIdx = 0;
    this._diffImages = null;
    this._histDrawnRoles = new Set();
    this._peakingDrawnRoles = new Set();
    this._blinkiesDrawnRoles = new Set();
    this._faceDrawnRoles = new Set();
    this.showBlinkies = false;
    this.compositionMode = "off";
    this.peakingColor = "green";
    this.peakingThreshold = 115;
    this._afDataByRole = { A: null, B: null };
    this._afResizeObserver = null;
    this._onWindowResizeAf = () => this._repositionAfOverlays();

    this.abBarEl = document.getElementById("inspector-ab-bar");
    this.selectAEl = document.getElementById("select-compare-a");
    this.selectBEl = document.getElementById("select-compare-b");
    this.btnSwapEl = document.getElementById("btn-compare-swap");
    this.zoomControlsEl = document.getElementById("inspector-zoom-controls");
    this.btnZoom1to1El = document.getElementById("btn-zoom-1to1");
    this.btnEyeJumpEl = document.getElementById("btn-eye-jump");
    this.btnFaceOverlayEl = document.getElementById("btn-face-overlay");
    this.btnAfPointsEl = document.getElementById("btn-compare-af-points");
    this.btnPeakingEl = document.getElementById("btn-toggle-peaking");
    this.btnBlinkiesEl = document.getElementById("btn-compare-blinkies");
    this.btnGridEl = document.getElementById("btn-compare-grid");
    this.btnHistogramEl = document.getElementById("btn-toggle-histogram");
    this.btnRawHoldEl = document.getElementById("btn-compare-raw-hold");
    this.videoBarEl = document.getElementById("inspector-video-bar");
    this.videoModeControlEl = document.getElementById("video-mode-control");
    this.btnVideoPlayBothEl = document.getElementById("btn-video-play-both");

    this.selectAEl?.addEventListener("change", () => {
      if (this.selectAEl.value) {
        this.callbacks.onSelectCompareA?.(this.selectAEl.value);
      }
    });
    this.selectBEl?.addEventListener("change", () => {
      if (this.selectBEl.value) {
        this.callbacks.onSelectCompareB?.(this.selectBEl.value);
      }
    });
    this.btnSwapEl?.addEventListener("click", () => {
      this.callbacks.onSwapCompare?.();
    });

    this.zoomReadoutEl = document.getElementById("zoom-level-text");
    document.getElementById("btn-zoom-in")?.addEventListener("click", () => this.adjustZoom(0.5));
    document.getElementById("btn-zoom-out")?.addEventListener("click", () => this.adjustZoom(-0.5));
    document.getElementById("btn-zoom-reset")?.addEventListener("click", () => this.resetZoom());
    this.btnZoom1to1El?.addEventListener("click", () => this.toggleOneToOneZoom());
    this.btnEyeJumpEl?.addEventListener("click", () => this.jumpToEyeFocus());
    this.btnFaceOverlayEl?.addEventListener("click", () => this.toggleFaceOverlay());
    this.btnAfPointsEl?.addEventListener("click", () => this.toggleAfPointOverlay());
    this.btnPeakingEl?.addEventListener("click", (e) => {
      if (e.shiftKey && this.showPeaking) {
        this.cyclePeakingColor();
      } else {
        this.togglePeaking();
      }
    });
    this.btnBlinkiesEl?.addEventListener("click", () => this.toggleBlinkies());
    this.btnGridEl?.addEventListener("click", () => this.cycleCompositionGrid());
    this.btnHistogramEl?.addEventListener("click", () => this.toggleHistogram());

    this.modeControlEl?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-compare-mode], [data-compare]");
      if (!btn) return;
      this.setMode(btn.dataset.compareMode || btn.dataset.compare);
    });

    this.videoModeControlEl?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-video-mode]");
      if (!btn) return;
      this.setVideoMode(btn.dataset.videoMode);
    });

    this.btnVideoPlayBothEl?.addEventListener("click", () => {
      this.togglePlayPauseBoth();
    });

    this.btnRawHoldEl?.addEventListener("pointerdown", (e) => {
      e.preventDefault();
      this.setRawPreviewHeld(true);
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((evName) => {
      this.btnRawHoldEl?.addEventListener(evName, () => {
        if (this.rawPreviewHeld) this.setRawPreviewHeld(false);
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
      const isBackslash = e.key === "\\" || e.code === "Backslash";
      const isAfToggle = !e.shiftKey && (e.key === "a" || e.key === "A");
      if (!isBackslash && !isAfToggle) return;
      const tag = (e.target?.tagName || "").toUpperCase();
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || e.target?.isContentEditable) return;
      if (
        document.querySelector(
          ".modal-backdrop:not(.hidden), .survey-overlay:not(.hidden), .review-overlay:not(.hidden), .cmd-palette-backdrop:not(.hidden)"
        )
      ) {
        return;
      }
      if (!this.bodyEl || this.bodyEl.offsetParent === null) return;
      if (!this.metaA?.path && !this.metaB?.path) return;
      if (isAfToggle) {
        if (this.zoomControlsEl?.classList.contains("hidden")) return;
        e.preventDefault();
        this.toggleAfPointOverlay();
        return;
      }
      e.preventDefault();
      this.setRawPreviewHeld(true);
    });

    window.addEventListener("resize", this._onWindowResizeAf);

    document.addEventListener("keyup", (e) => {
      if ((e.key === "\\" || e.code === "Backslash") && this.rawPreviewHeld) {
        this.setRawPreviewHeld(false);
      }
    });

    window.addEventListener("blur", () => {
      if (this.rawPreviewHeld) this.setRawPreviewHeld(false);
    });
  }

  _buildImageUrl(path, raw = false) {
    if (!path) return "";
    const base = `/api/image?path=${encodeURIComponent(path)}&max_dim=1400${raw ? "&raw_preview=1" : ""}`;
    return this._withPreviewRev(base);
  }

  setRawPreviewHeld(active) {
    const hasImg = Boolean(this.metaA?.path || this.metaB?.path);
    const next = Boolean(active && hasImg);
    this.rawPreviewHeld = next;
    const pill = document.getElementById("compare-raw-pill");
    pill?.classList.toggle("hidden", !next);
    this.btnRawHoldEl?.classList.toggle("active", next);
    this.btnRawHoldEl?.setAttribute("aria-pressed", String(next));
    if (!this.bodyEl) return;
    if (this.metaA?.path) {
      const urlA = this._buildImageUrl(this.metaA.path, next);
      this.bodyEl.querySelectorAll('img[data-hist-role="A"]').forEach((img) => {
        if (img.getAttribute("src") !== urlA) img.src = urlA;
      });
    }
    if (this.metaB?.path) {
      const urlB = this._buildImageUrl(this.metaB.path, next);
      this.bodyEl.querySelectorAll('img[data-hist-role="B"]').forEach((img) => {
        if (img.getAttribute("src") !== urlB) img.src = urlB;
      });
    }
  }

  setPreviewRev(rev) {
    const n = Number(rev);
    this.previewRev = Number.isFinite(n) && n > 0 ? Math.round(n) : 0;
  }

  _withPreviewRev(url) {
    if (!url || !this.previewRev) return url;
    const sep = url.includes("?") ? "&" : "?";
    return `${url}${sep}_pv=${this.previewRev}`;
  }

  setMode(mode) {
    this.mode = ["side-by-side", "wipe", "diff"].includes(mode) ? mode : "side-by-side";
    this.modeControlEl?.querySelectorAll("[data-compare-mode], [data-compare]").forEach((btn) => {
      const btnMode = btn.dataset.compareMode || btn.dataset.compare;
      btn.classList.toggle("active", btnMode === this.mode);
    });
    if (this.currentSet) {
      this.render(this.currentSet, this.pathA, this.pathB, this.selectedPaths, true);
    }
  }

  setVideoMode(vmode) {
    this.videoMode = vmode === "play" ? "play" : "frame";
    this.videoModeControlEl?.querySelectorAll("[data-video-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.videoMode === this.videoMode);
    });
    if (this.currentSet) {
      this.render(this.currentSet, this.pathA, this.pathB, this.selectedPaths, true);
    }
  }

  togglePlayPauseBoth() {
    const videos = [...this.bodyEl.querySelectorAll("video")];
    if (!videos.length) return;
    const anyPaused = videos.some((v) => v.paused || v.ended);
    if (anyPaused) {
      videos.forEach((v) => v.play().catch(() => {}));
    } else {
      videos.forEach((v) => v.pause());
    }
  }

  setZoom(nextZoom, keepOneToOne = false) {
    const clamped = Math.max(1, Math.min(8, Math.round(nextZoom * 100) / 100));
    this.zoom = clamped;
    if (!keepOneToOne) {
      this.isOneToOne = false;
    }
    if (this.zoom <= 1) {
      this.panX = 0;
      this.panY = 0;
      if (!keepOneToOne) this.isOneToOne = false;
    }
    this._syncOneToOneButton();
    this._applyZoomTransform();
  }

  adjustZoom(delta) {
    this.setZoom(this.zoom + delta, false);
  }

  resetZoom() {
    this.zoom = 1;
    this.panX = 0;
    this.panY = 0;
    this.isOneToOne = false;
    this._syncOneToOneButton();
    this._applyZoomTransform();
  }

  _syncOneToOneButton() {
    if (!this.btnZoom1to1El) return;
    this.btnZoom1to1El.setAttribute("aria-pressed", String(this.isOneToOne));
    this.btnZoom1to1El.classList.toggle("active", this.isOneToOne);
  }

  _getFacesForMeta(meta) {
    return Array.isArray(meta?.faces) ? meta.faces.filter((f) => f && typeof f === "object") : [];
  }

  _getActiveFaces() {
    const facesB = this._getFacesForMeta(this.metaB);
    if (facesB.length > 0) {
      return { faces: facesB, role: this.metaA && this.metaB && this.metaA.path !== this.metaB.path ? "B" : "A" };
    }
    const facesA = this._getFacesForMeta(this.metaA);
    if (facesA.length > 0) {
      return { faces: facesA, role: "A" };
    }
    return { faces: [], role: "A" };
  }

  _hasAnyFaces() {
    return this._getFacesForMeta(this.metaA).length > 0 || this._getFacesForMeta(this.metaB).length > 0;
  }

  _syncFaceButtons(enabled) {
    const hasFaces = Boolean(enabled);
    if (this.btnEyeJumpEl) {
      this.btnEyeJumpEl.disabled = !hasFaces;
    }
    if (this.btnFaceOverlayEl) {
      this.btnFaceOverlayEl.disabled = !hasFaces;
      const active = hasFaces && this.showFaceOverlay;
      this.btnFaceOverlayEl.setAttribute("aria-pressed", String(active));
      this.btnFaceOverlayEl.classList.toggle("active", active);
    }
  }

  jumpToEyeFocus() {
    if (this.zoomControlsEl?.classList.contains("hidden")) return;
    const { faces, role } = this._getActiveFaces();
    if (!faces.length) return;

    const idx = this.eyeJumpIdx % faces.length;
    const face = faces[idx];
    this.eyeJumpIdx = (idx + 1) % faces.length;

    const { cx, cy } = computeEyeFocusPoint(face);

    const imgs = [...this.bodyEl.querySelectorAll("img.zoomable-img")];
    const targetImg =
      imgs.find((img) => img.dataset.histRole === role && img.naturalWidth > 0 && img.clientWidth > 0) ||
      imgs.find((img) => img.naturalWidth > 0 && img.clientWidth > 0);

    const applyJump = (img) => {
      if (!img || !img.naturalWidth || !img.naturalHeight || !img.clientWidth || !img.clientHeight) return;
      const boxW = img.clientWidth;
      const boxH = img.clientHeight;
      const fitScale = Math.min(boxW / img.naturalWidth, boxH / img.naturalHeight);
      const drawW = img.naturalWidth * fitScale;
      const drawH = img.naturalHeight * fitScale;
      if (drawW <= 0 || drawH <= 0) return;

      const factor = img.naturalWidth / drawW;
      const targetZoom = Math.max(1.5, Math.min(8, Math.round(factor * 100) / 100));
      this.isOneToOne = true;
      this.panX = Math.round((0.5 - cx) * drawW * targetZoom);
      this.panY = Math.round((0.5 - cy) * drawH * targetZoom);
      this.setZoom(targetZoom, true);
    };

    if (targetImg) {
      applyJump(targetImg);
      return;
    }

    const pendingImg = imgs.find((img) => img.dataset.histRole === role) || imgs[0];
    if (pendingImg) {
      const token = this._renderToken;
      pendingImg.addEventListener(
        "load",
        () => {
          if (this._renderToken !== token) return;
          applyJump(pendingImg);
        },
        { once: true }
      );
      return;
    }

    const diffCanvas = this.bodyEl.querySelector("#diff-canvas");
    if (diffCanvas && diffCanvas.width > 0 && diffCanvas.clientWidth > 0) {
      const boxW = diffCanvas.clientWidth;
      const boxH = diffCanvas.clientHeight;
      const fitScale = Math.min(boxW / diffCanvas.width, boxH / diffCanvas.height);
      const drawW = diffCanvas.width * fitScale;
      const drawH = diffCanvas.height * fitScale;
      const factor = diffCanvas.width / drawW;
      const targetZoom = Math.max(1.5, Math.min(8, Math.round(factor * 100) / 100));
      this.isOneToOne = true;
      this.panX = Math.round((0.5 - cx) * drawW * targetZoom);
      this.panY = Math.round((0.5 - cy) * drawH * targetZoom);
      this.setZoom(targetZoom, true);
    }
  }

  toggleFaceOverlay() {
    if (!this._hasAnyFaces()) return;
    this.showFaceOverlay = !this.showFaceOverlay;
    this._syncFaceButtons(true);
    this.bodyEl.querySelectorAll(".face-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showFaceOverlay);
    });
    if (this.showFaceOverlay) {
      this._scheduleFaceOverlays(this._renderToken);
    }
  }

  _getAfPointsForRole(role) {
    const exif = this._afDataByRole?.[role];
    return Array.isArray(exif?.af_points) ? exif.af_points : [];
  }

  _hasAnyAfPoints() {
    return this._getAfPointsForRole("A").length > 0 || this._getAfPointsForRole("B").length > 0;
  }

  _getAfBrandLabel() {
    const brand = this._afDataByRole?.A?.af_camera_brand || this._afDataByRole?.B?.af_camera_brand || "";
    return formatAfBrandLabel(brand);
  }

  _syncAfButton() {
    const btn = this.btnAfPointsEl || document.getElementById("btn-compare-af-points");
    if (!btn) return;
    this.btnAfPointsEl = btn;
    const hasAf = this._hasAnyAfPoints();
    btn.disabled = !hasAf;
    const active = hasAf && this.showAfPoints;
    btn.classList.toggle("active", active);
    btn.setAttribute("aria-pressed", String(active));
    const brand = this._getAfBrandLabel();
    btn.title = hasAf
      ? brand
        ? `Toggle Camera AF Points overlay (A) — AF (${brand})`
        : "Toggle Camera AF Points overlay (A)"
      : "No Camera AF Points available in EXIF";
  }

  toggleAfPointOverlay() {
    if (!this._hasAnyAfPoints()) return;
    this.showAfPoints = !this.showAfPoints;
    this.afPointsVisible = this.showAfPoints;
    this._syncAfButton();
    if (this.showAfPoints) {
      this._scheduleAfOverlays(this._renderToken);
    } else {
      this._disconnectAfObserver();
      this.bodyEl?.querySelectorAll(".af-point-overlay").forEach((el) => {
        el.classList.add("hidden");
        el.replaceChildren();
      });
    }
  }

  _disconnectAfObserver() {
    if (this._afResizeObserver) {
      this._afResizeObserver.disconnect();
      this._afResizeObserver = null;
    }
  }

  _repositionAfOverlays() {
    if (!this.showAfPoints || !this.bodyEl || this.mode === "diff") return;
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role || !img.complete || !img.naturalWidth) return;
      const overlay = this.bodyEl.querySelector(`.af-point-overlay[data-af-role="${role}"]`);
      if (!overlay) return;
      renderAfPointOverlay(overlay, img, this._getAfPointsForRole(role), true);
    });
    this._applyZoomTransform();
  }

  _scheduleAfOverlays(token) {
    if (this._renderToken !== token || !this.showAfPoints || this.mode === "diff" || !this.bodyEl) return;
    this._disconnectAfObserver();
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    if (typeof ResizeObserver !== "undefined") {
      this._afResizeObserver = new ResizeObserver(() => {
        if (this._renderToken !== token || !this.showAfPoints) return;
        this._repositionAfOverlays();
      });
    }
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role) return;
      const stage = img.closest(".sbs-img-stage, .wipe-layer");
      if (this._afResizeObserver && stage) {
        this._afResizeObserver.observe(stage);
      }
      const draw = () => {
        if (this._renderToken !== token || !this.showAfPoints) return;
        const overlay = this.bodyEl?.querySelector(`.af-point-overlay[data-af-role="${role}"]`);
        if (!overlay) return;
        renderAfPointOverlay(overlay, img, this._getAfPointsForRole(role), true);
        this._applyZoomTransform();
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  toggleOneToOneZoom() {
    if (this.zoomControlsEl?.classList.contains("hidden")) return;
    if (this.isOneToOne) {
      this.resetZoom();
      return;
    }
    let factor = 1;
    const imgs = [...this.bodyEl.querySelectorAll("img.zoomable-img")];
    const validImg = imgs.find((img) => img.naturalWidth > 0 && img.clientWidth > 0);
    if (validImg) {
      factor = validImg.naturalWidth / validImg.clientWidth;
    } else {
      const diffCanvas = this.bodyEl.querySelector("#diff-canvas");
      if (diffCanvas && diffCanvas.width > 0 && diffCanvas.clientWidth > 0) {
        factor = diffCanvas.width / diffCanvas.clientWidth;
      } else {
        return;
      }
    }
    const clamped = Math.max(1, Math.min(8, Math.round(factor * 100) / 100));
    this.isOneToOne = true;
    this.panX = 0;
    this.panY = 0;
    this.setZoom(clamped, true);
  }

  togglePeaking() {
    this.showPeaking = !this.showPeaking;
    if (this.btnPeakingEl) {
      this.btnPeakingEl.setAttribute("aria-pressed", String(this.showPeaking));
      this.btnPeakingEl.classList.toggle("active", this.showPeaking);
    }
    this.bodyEl.querySelectorAll(".peaking-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showPeaking);
    });
    if (this.showPeaking) {
      this._schedulePeaking(this._renderToken);
    }
  }

  toggleBlinkies(force = null) {
    this.showBlinkies = force === null ? !this.showBlinkies : Boolean(force);
    if (this.btnBlinkiesEl) {
      this.btnBlinkiesEl.setAttribute("aria-pressed", String(this.showBlinkies));
      this.btnBlinkiesEl.classList.toggle("active", this.showBlinkies);
    }
    this.bodyEl.querySelectorAll(".clipping-overlay").forEach((canvas) => {
      canvas.classList.toggle("hidden", !this.showBlinkies);
    });
    if (this.showBlinkies) {
      this._scheduleBlinkies(this._renderToken);
    }
    return this.showBlinkies;
  }

  cyclePeakingColor() {
    const colors = Object.keys(PEAKING_COLOR_PALETTE);
    const idx = colors.indexOf(this.peakingColor);
    this.peakingColor = colors[(idx + 1) % colors.length];
    this._peakingDrawnRoles.clear();
    if (this.showPeaking) {
      this._schedulePeaking(this._renderToken);
    }
    return this.peakingColor;
  }

  cycleCompositionGrid(nextMode = null) {
    if (nextMode !== null && COMPOSITION_MODES.includes(nextMode)) {
      this.compositionMode = nextMode;
    } else {
      const idx = COMPOSITION_MODES.indexOf(this.compositionMode);
      this.compositionMode = COMPOSITION_MODES[(idx + 1) % COMPOSITION_MODES.length];
    }
    const active = this.compositionMode !== "off";
    if (this.btnGridEl) {
      this.btnGridEl.setAttribute("aria-pressed", String(active));
      this.btnGridEl.classList.toggle("active", active);
      this.btnGridEl.textContent = COMPOSITION_LABELS[this.compositionMode] || "Grid";
    }
    this._renderCompositionOverlays();
    return this.compositionMode;
  }

  _renderCompositionOverlays() {
    this.bodyEl.querySelectorAll("svg.composition-overlay").forEach((svg) => {
      renderCompositionGrid(svg, this.compositionMode);
    });
  }

  toggleHistogram() {
    this.showHistogram = !this.showHistogram;
    if (this.btnHistogramEl) {
      this.btnHistogramEl.setAttribute("aria-pressed", String(this.showHistogram));
      this.btnHistogramEl.classList.toggle("active", this.showHistogram);
    }
    const row = this.bodyEl.querySelector("#inspector-histogram-row");
    if (!row) return;
    row.classList.toggle("hidden", !this.showHistogram);
    if (this.showHistogram) {
      this._scheduleHistograms(this._renderToken);
    }
  }

  _applyZoomTransform() {
    if (this.zoomReadoutEl) {
      this.zoomReadoutEl.textContent = `${Math.round(this.zoom * 100)}%`;
    }
    const transform = `translate3d(${this.panX}px, ${this.panY}px, 0) scale(${this.zoom})`;
    this.bodyEl.querySelectorAll(".zoomable-img, .diff-canvas, .peaking-overlay, .clipping-overlay, .composition-overlay, .face-overlay, .af-point-overlay").forEach((img) => {
      img.style.transform = transform;
    });
    const isZoomed = this.zoom > 1;
    this.bodyEl.querySelectorAll(".sbs-img-stage, .wipe-stage, .diff-stage").forEach((stage) => {
      stage.classList.toggle("zoomed", isZoomed);
    });
  }

  clear() {
    this.currentMeta = null;
    this.metaA = null;
    this.metaB = null;
    this.currentSet = null;
    this.pathA = null;
    this.pathB = null;
    this.eyeJumpIdx = 0;
    this._faceDrawnRoles.clear();
    this._afDataByRole = { A: null, B: null };
    this._disconnectAfObserver();
    this._syncFaceButtons(false);
    this._syncAfButton();
    this._renderToken++;
    this.resetZoom();
    this.abBarEl?.classList.add("hidden");
    this.videoBarEl?.classList.add("hidden");
    this.btnVideoPlayBothEl?.classList.add("hidden");
    this.modeControlEl?.classList.remove("hidden");
    this.zoomControlsEl?.classList.remove("hidden");
    this.bodyEl.innerHTML = `
      <div class="empty-state compact">
        <div class="empty-state-icon">
          <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><rect x="3" y="3" width="18" height="18" rx="2"/><line x1="12" y1="3" x2="12" y2="21"/></svg>
        </div>
        <h3>Visual Compare</h3>
        <p>Click any file to set <strong>B</strong>, or <kbd>Shift</kbd>+Click to pin <strong>A</strong>.</p>
      </div>
    `;
  }

  updateSelectionButtons(selectedPaths) {
    this.selectedPaths = selectedPaths || new Set();
    const applyBtn = (id, label, path, isProtected) => {
      const btn = this.bodyEl.querySelector(`#${id}`);
      if (!btn) return;
      const isSel = !isProtected && Boolean(path) && this.selectedPaths.has(path);
      btn.disabled = Boolean(isProtected);
      btn.classList.toggle("is-selected", isSel);
      btn.textContent = isProtected ? `${label} Locked` : isSel ? `Selected ${label} ✓` : `Select ${label}`;
    };
    const metas = this.currentSet?.metas || [];
    const metaA = metas.find((m) => m.path === this.pathA);
    const metaB = metas.find((m) => m.path === this.pathB);
    applyBtn("insp-select-a", "A", this.pathA, metaA?.is_protected);
    applyBtn("insp-select-b", "B", this.pathB, metaB?.is_protected);
  }

  _syncAbDropdowns(metas, refMeta, compMeta) {
    if (!this.abBarEl || !this.selectAEl || !this.selectBEl) return;
    if (metas.length < 2) {
      this.abBarEl.classList.add("hidden");
      return;
    }
    const optsHtml = metas
      .map((m, idx) => {
        const suffix = m.is_best ? " (BEST)" : "";
        return `<option value="${escapeHtml(m.path)}">#${idx + 1} · ${escapeHtml(m.name)}${suffix}</option>`;
      })
      .join("");
    this.selectAEl.innerHTML = optsHtml;
    this.selectBEl.innerHTML = optsHtml;
    this.selectAEl.value = refMeta.path;
    this.selectBEl.value = compMeta.path;
    this.abBarEl.classList.remove("hidden");
  }

  async _fetchExif(path) {
    if (this.exifCache.has(path)) {
      return this.exifCache.get(path);
    }
    const cacheSet = (key, val) => {
      if (this.exifCache.size >= 200) {
        const firstKey = this.exifCache.keys().next().value;
        if (firstKey !== undefined) this.exifCache.delete(firstKey);
      }
      this.exifCache.set(key, val);
    };
    try {
      const resp = await fetch(`/api/exif?path=${encodeURIComponent(path)}`);
      if (!resp.ok) throw new Error("EXIF fetch failed");
      const data = await resp.json();
      cacheSet(path, data);
      return data;
    } catch {
      const fallback = { path, has_exif: false };
      cacheSet(path, fallback);
      return fallback;
    }
  }

  render(dupSet, pathA, pathB, selectedPaths = new Set(), preserveZoom = false) {
    const prevSetId = this.currentSet?.id;
    this.currentSet = dupSet;
    this.selectedPaths = selectedPaths || new Set();
    const metas = dupSet?.metas || [];
    if (!dupSet || !metas.length) {
      this.clear();
      return;
    }

    const bestIdx = typeof dupSet?.best_index === "number" && dupSet.best_index >= 0 && dupSet.best_index < metas.length
      ? dupSet.best_index
      : Math.max(0, metas.findIndex((m) => m.is_best));
    const bestMeta = metas[bestIdx] || metas[0];

    const refMeta = metas.find((m) => m.path === pathA) || bestMeta;
    let compMeta = metas.find((m) => m.path === pathB);
    if (!compMeta) {
      compMeta = metas.find((m) => m.path !== refMeta.path) || refMeta;
    }

    const prevPathA = this.pathA;
    const prevPathB = this.pathB;
    this.pathA = refMeta.path;
    this.pathB = compMeta.path;
    this.metaA = refMeta;
    this.metaB = compMeta;
    this.currentMeta = compMeta;

    if (dupSet?.id !== prevSetId || prevPathA !== this.pathA || prevPathB !== this.pathB) {
      this.eyeJumpIdx = 0;
    }

    if (!preserveZoom && dupSet?.id !== prevSetId) {
      this.zoom = 1;
      this.panX = 0;
      this.panY = 0;
      this.isOneToOne = false;
      this._syncOneToOneButton();
    }

    const token = ++this._renderToken;
    this._diffImages = null;
    this._histDrawnRoles.clear();
    this._peakingDrawnRoles.clear();
    this._blinkiesDrawnRoles.clear();
    this._faceDrawnRoles.clear();
    this._disconnectAfObserver();
    this._syncAbDropdowns(metas, refMeta, compMeta);

    const isAudioCompare = isAudioMeta(refMeta) || isAudioMeta(compMeta);
    const isVideoCompare = !isAudioCompare && (isVideoMeta(refMeta) || isVideoMeta(compMeta));
    const isVideoPlay = isVideoCompare && this.videoMode === "play";
    const hasFaces = !isAudioCompare && !isVideoPlay && this._hasAnyFaces();
    this._syncFaceButtons(hasFaces);

    this.videoBarEl?.classList.toggle("hidden", !isVideoCompare);
    this.videoModeControlEl?.querySelectorAll("[data-video-mode]").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.videoMode === this.videoMode);
    });
    this.btnVideoPlayBothEl?.classList.toggle("hidden", !isVideoPlay);
    this.modeControlEl?.classList.toggle("hidden", isAudioCompare || isVideoPlay || metas.length < 2);
    this.zoomControlsEl?.classList.toggle("hidden", isAudioCompare || isVideoPlay);

    const refUrl = this._buildImageUrl(refMeta.path, this.rawPreviewHeld);
    const compUrl = this._buildImageUrl(compMeta.path, this.rawPreviewHeld);

    const isASelected = !refMeta.is_protected && this.selectedPaths.has(refMeta.path);
    const isBSelected = !compMeta.is_protected && this.selectedPaths.has(compMeta.path);
    const selectABtnHtml = `
      <button type="button" class="btn btn-xs btn-ab-select btn-ab-select-a ${isASelected ? "is-selected" : ""}"
              id="insp-select-a" ${refMeta.is_protected ? "disabled" : ""}
              title="${refMeta.is_protected ? "Protected file cannot be selected" : "Toggle selection for A"}">
        ${refMeta.is_protected ? "A Locked" : isASelected ? "Selected A &#10003;" : "Select A"}
      </button>
    `;
    const selectBBtnHtml = `
      <button type="button" class="btn btn-xs btn-ab-select btn-ab-select-b ${isBSelected ? "is-selected" : ""}"
              id="insp-select-b" ${compMeta.is_protected ? "disabled" : ""}
              title="${compMeta.is_protected ? "Protected file cannot be selected" : "Toggle selection for B"}">
        ${compMeta.is_protected ? "B Locked" : isBSelected ? "Selected B &#10003;" : "Select B"}
      </button>
    `;

    const aHeadLabel = refMeta.is_best ? "A · BEST" : "A";
    const bHeadLabel = compMeta.is_best ? "B · BEST" : "B";
    const cachedExifA = this.exifCache.get(refMeta.path) || null;
    const cachedExifB = this.exifCache.get(compMeta.path) || null;
    this._afDataByRole = {
      A: isAudioCompare || isVideoPlay ? null : cachedExifA,
      B: isAudioCompare || isVideoPlay || metas.length < 2 ? null : cachedExifB,
    };
    this._syncAfButton();
    const editPillA = renderCompareEditPillHtml(refMeta, cachedExifA);
    const editPillB = renderCompareEditPillHtml(compMeta, cachedExifB);
    const editSlotAHtml = `<span class="compare-edit-pill-slot" data-compare-edit-slot="A">${editPillA}</span>`;
    const editSlotBHtml = `<span class="compare-edit-pill-slot" data-compare-edit-slot="B">${editPillB}</span>`;
    const wipeSlotAHtml = `<span class="compare-edit-pill-slot" data-compare-edit-slot="A">${editPillA ? ` ${editPillA}` : ""}</span>`;
    const wipeSlotBHtml = `<span class="compare-edit-pill-slot" data-compare-edit-slot="B">${editPillB ? ` ${editPillB}` : ""}</span>`;

    let visualHtml = "";
    if (isAudioCompare) {
      const renderAudioCard = (meta, role, selectBtnHtml) => {
        const badgeCls = role === "A" ? "compare-badge-a" : "compare-badge-b";
        const cardCls = role === "A" ? "sbs-card-a" : "sbs-card-b";
        const ext = String(meta.name || "").split(".").pop() || "AUDIO";
        const codecLabel = String(meta.codec || ext).toUpperCase();
        const codecPillCls = meta.lossless ? "pill-audio-lossless" : "pill-audio-lossy";
        const mediaUrl = `/api/media?path=${encodeURIComponent(meta.path)}`;
        const subParts = [];
        if (typeof meta.bitrate === "number" && meta.bitrate > 0) subParts.push(formatBitrate(meta.bitrate));
        if (typeof meta.sample_rate === "number" && meta.sample_rate > 0) subParts.push(formatSampleRate(meta.sample_rate));
        if (typeof meta.duration === "number") subParts.push(formatDuration(meta.duration));
        return `
          <div class="sbs-card audio-compare-card ${cardCls}">
            <div class="sbs-card-head">
              <div class="sbs-card-pills">
                <span class="compare-badge ${badgeCls}">${role}</span>
                ${meta.is_best ? `<span class="pill pill-best">BEST</span>` : ""}
                ${meta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                <span class="pill ${codecPillCls}">${escapeHtml(codecLabel)}</span>
              </div>
            </div>
            <div class="audio-compare-body">
              <div class="audio-compare-meta">
                <span class="audio-compare-glyph" aria-hidden="true">&#9834;</span>
                <div class="audio-compare-titles">
                  <div class="audio-compare-name" title="${escapeHtml(meta.path)}">${escapeHtml(meta.name)}</div>
                  <div class="audio-compare-sub">${escapeHtml(subParts.join(" · ") || formatBytes(meta.size))}</div>
                </div>
              </div>
              <audio class="audio-compare-player" controls preload="metadata" src="${mediaUrl}"></audio>
            </div>
            <div class="sbs-card-foot">
              <div class="sbs-card-name" title="${escapeHtml(meta.path)}">${escapeHtml(formatBytes(meta.size))}</div>
              ${selectBtnHtml}
            </div>
          </div>
        `;
      };

      visualHtml = metas.length >= 2
        ? `<div class="audio-compare-grid">${renderAudioCard(refMeta, "A", selectABtnHtml)}${renderAudioCard(compMeta, "B", selectBBtnHtml)}</div>`
        : `<div class="audio-compare-grid audio-compare-single">${renderAudioCard(compMeta, "A", selectABtnHtml)}</div>`;
    } else if (isVideoPlay) {
      const renderVideoCard = (meta, role, selectBtnHtml, slotHtml) => {
        const badgeCls = role === "A" ? "compare-badge-a" : "compare-badge-b";
        const cardCls = role === "A" ? "sbs-card-a" : "sbs-card-b";
        const mediaUrl = `/api/media?path=${encodeURIComponent(meta.path)}`;
        const fallbackImgUrl = this._withPreviewRev(`/api/image?path=${encodeURIComponent(meta.path)}&max_dim=1400`);
        const playerEl = isVideoMeta(meta)
          ? `<video class="video-compare-player" controls preload="metadata" src="${mediaUrl}"></video>`
          : `<img class="video-fallback-img" src="${fallbackImgUrl}" alt="${escapeHtml(meta.name)}" />`;
        return `
          <div class="sbs-card video-compare-card ${cardCls}">
            <div class="sbs-card-head">
              <div class="sbs-card-pills">
                <span class="compare-badge ${badgeCls}">${role}</span>
                ${meta.is_best ? `<span class="pill pill-best">BEST</span>` : ""}
                ${meta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                ${isVideoMeta(meta) ? `<span class="pill pill-video">VIDEO</span>` : ""}
                ${slotHtml}
              </div>
            </div>
            <div class="video-stage">
              ${playerEl}
            </div>
            <div class="sbs-card-foot">
              <div class="sbs-card-name" title="${escapeHtml(meta.path)}">${escapeHtml(meta.name)}</div>
              ${isVideoMeta(meta) ? `<button type="button" class="btn btn-secondary btn-xs btn-grab-frame" data-grab-frame-path="${escapeHtml(meta.path)}" title="Save current video frame as a full-resolution JPEG">Save Frame as JPG</button>` : ""}
              ${selectBtnHtml}
            </div>
          </div>
        `;
      };

      visualHtml = metas.length >= 2
        ? `<div class="sbs-grid video-compare-grid">${renderVideoCard(refMeta, "A", selectABtnHtml, editSlotAHtml)}${renderVideoCard(compMeta, "B", selectBBtnHtml, editSlotBHtml)}</div>`
        : `<div class="video-compare-single">${renderVideoCard(compMeta, "A", selectABtnHtml, editSlotAHtml)}</div>`;
    } else if (metas.length >= 2) {
      if (this.mode === "wipe") {
        visualHtml = `
          <div class="wipe-stage" id="wipe-stage" title="Drag handle to wipe, wheel to zoom, drag when zoomed to pan">
            <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="compare-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
            <div class="wipe-layer">
              <img class="zoomable-img" data-hist-role="B" src="${compUrl}" alt="${escapeHtml(compMeta.name)}" data-img-fallback="hide" />
              <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="B" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="B" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="B" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
              <canvas class="face-overlay zoomable-img ${this.showFaceOverlay && hasFaces ? "" : "hidden"}" data-face-role="B" aria-hidden="true"></canvas>
              <div class="af-point-overlay hidden" data-af-role="B" aria-hidden="true"></div>
            </div>
            <div class="wipe-layer" id="wipe-top-layer" style="clip-path: inset(0 ${100 - this.wipePercent}% 0 0);">
              <img class="zoomable-img" data-hist-role="A" src="${refUrl}" alt="${escapeHtml(refMeta.name)}" data-img-fallback="hide" />
              <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
              <canvas class="face-overlay zoomable-img ${this.showFaceOverlay && hasFaces ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
              <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
            </div>
            <div class="wipe-divider" id="wipe-divider" style="left: ${this.wipePercent}%;">
              <div class="wipe-handle" id="wipe-handle">&harr;</div>
            </div>
            <span class="wipe-label wipe-label-a">${escapeHtml(aHeadLabel)}${wipeSlotAHtml}</span>
            <span class="wipe-label wipe-label-b">${escapeHtml(bHeadLabel)}${wipeSlotBHtml}</span>
          </div>
          <div class="wipe-select-bar">
            ${selectABtnHtml}
            ${selectBBtnHtml}
          </div>
        `;
      } else if (this.mode === "diff") {
        visualHtml = `
          <div class="diff-stage" id="diff-stage" title="Wheel to zoom, drag when zoomed to pan, double-click to toggle zoom">
            <canvas class="diff-canvas zoomable-img" id="diff-canvas"></canvas>
            <span class="wipe-label wipe-label-a">${escapeHtml(aHeadLabel)}${wipeSlotAHtml}</span>
            <span class="diff-info-badge" id="diff-info-badge">Computing diff&hellip;</span>
            <span class="wipe-label wipe-label-b">${escapeHtml(bHeadLabel)}${wipeSlotBHtml}</span>
          </div>
          <div class="wipe-select-bar">
            ${selectABtnHtml}
            ${selectBBtnHtml}
          </div>
        `;
      } else {
        visualHtml = `
          <div class="sbs-grid">
            <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="compare-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
            <div class="sbs-card sbs-card-a">
              <div class="sbs-card-head">
                <div class="sbs-card-pills">
                  <span class="compare-badge compare-badge-a">A</span>
                  ${refMeta.is_best ? `<span class="pill pill-best">BEST</span>` : ""}
                  ${refMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                  ${editSlotAHtml}
                </div>
              </div>
              <div class="sbs-img-stage" data-ocr-path="${escapeHtml(refMeta.path)}" title="Wheel to zoom, drag to pan">
                <img class="zoomable-img" data-hist-role="A" src="${refUrl}" alt="${escapeHtml(refMeta.name)}" data-img-fallback="no-preview" />
                <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
                <canvas class="face-overlay zoomable-img ${this.showFaceOverlay && hasFaces ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
                <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
              </div>
              <div class="sbs-card-foot">
                <div class="sbs-card-name" title="${escapeHtml(refMeta.path)}">${escapeHtml(refMeta.name)}</div>
                ${selectABtnHtml}
              </div>
            </div>
            <div class="sbs-card sbs-card-b">
              <div class="sbs-card-head">
                <div class="sbs-card-pills">
                  <span class="compare-badge compare-badge-b">B</span>
                  ${compMeta.is_best ? `<span class="pill pill-best">BEST</span>` : ""}
                  ${compMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
                  ${editSlotBHtml}
                </div>
              </div>
              <div class="sbs-img-stage" data-ocr-path="${escapeHtml(compMeta.path)}" title="Wheel to zoom, drag to pan">
                <img class="zoomable-img" data-hist-role="B" src="${compUrl}" alt="${escapeHtml(compMeta.name)}" data-img-fallback="no-preview" />
                <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="B" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="B" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="B" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
                <canvas class="face-overlay zoomable-img ${this.showFaceOverlay && hasFaces ? "" : "hidden"}" data-face-role="B" aria-hidden="true"></canvas>
                <div class="af-point-overlay hidden" data-af-role="B" aria-hidden="true"></div>
                <div id="inspector-ocr-overlay" class="inspector-ocr-overlay hidden" aria-hidden="true"></div>
              </div>
              <div class="sbs-card-foot">
                <div class="sbs-card-name" title="${escapeHtml(compMeta.path)}">${escapeHtml(compMeta.name)}</div>
                ${selectBBtnHtml}
              </div>
            </div>
          </div>
        `;
      }
    } else {
      visualHtml = `
        <div class="sbs-card">
          <div class="sbs-card-head">
            <div class="sbs-card-pills">
              <span class="compare-badge compare-badge-a">A</span>
              ${compMeta.is_best ? `<span class="pill pill-best">BEST</span>` : ""}
              ${compMeta.is_protected ? `<span class="pill pill-protected">PROTECTED</span>` : ""}
              ${editSlotAHtml}
            </div>
          </div>
          <div class="sbs-img-stage" data-ocr-path="${escapeHtml(compMeta.path)}" title="Wheel to zoom, drag to pan">
            <span class="raw-preview-pill ${this.rawPreviewHeld ? "" : "hidden"}" id="compare-raw-pill" aria-live="polite">ORIGINAL / RAW</span>
            <img class="zoomable-img" data-hist-role="A" src="${compUrl}" alt="${escapeHtml(compMeta.name)}" data-img-fallback="no-preview" />
            <canvas class="peaking-overlay zoomable-img ${this.showPeaking ? "" : "hidden"}" data-peaking-role="A" aria-hidden="true"></canvas>
            <canvas class="clipping-overlay zoomable-img ${this.showBlinkies ? "" : "hidden"}" data-clipping-role="A" aria-hidden="true"></canvas>
            <svg class="composition-overlay zoomable-img ${this.compositionMode === "off" ? "hidden" : ""}" data-grid-role="A" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true"></svg>
            <canvas class="face-overlay zoomable-img ${this.showFaceOverlay && hasFaces ? "" : "hidden"}" data-face-role="A" aria-hidden="true"></canvas>
            <div class="af-point-overlay hidden" data-af-role="A" aria-hidden="true"></div>
            <div id="inspector-ocr-overlay" class="inspector-ocr-overlay hidden" aria-hidden="true"></div>
          </div>
          <div class="sbs-card-foot">
            <div class="sbs-card-name">${escapeHtml(compMeta.name)}</div>
            ${selectABtnHtml}
          </div>
        </div>
      `;
    }

    // Metadata diff classes
    const refPx = resPixels(refMeta.resolution);
    const cmpPx = resPixels(compMeta.resolution);
    const resClass = refPx && cmpPx ? (cmpPx > refPx ? "diff-good" : cmpPx < refPx ? "diff-warn" : "") : "";
    const sizeClass = compMeta.size > refMeta.size ? "diff-bad" : compMeta.size < refMeta.size ? "diff-good" : "";

    let qualityRow = "";
    if (typeof refMeta.quality_score === "number" || typeof compMeta.quality_score === "number") {
      const rq = typeof refMeta.quality_score === "number" ? refMeta.quality_score : -1;
      const cq = typeof compMeta.quality_score === "number" ? compMeta.quality_score : -1;
      const qClass = cq > rq ? "diff-good" : cq < rq ? "diff-warn" : "";
      qualityRow = `
        <tr>
          <td>Quality</td>
          <td>${escapeHtml(formatQuality(refMeta))}</td>
          <td class="${qClass}">${escapeHtml(formatQuality(compMeta))}</td>
        </tr>
      `;
    }

    let aestheticRow = "";
    const hasRefAes = typeof refMeta.aesthetic_score === "number" && Number.isFinite(refMeta.aesthetic_score);
    const hasCmpAes = typeof compMeta.aesthetic_score === "number" && Number.isFinite(compMeta.aesthetic_score);
    if (hasRefAes || hasCmpAes) {
      const ra = hasRefAes ? refMeta.aesthetic_score : null;
      const ca = hasCmpAes ? compMeta.aesthetic_score : null;
      const refAesCls = ra !== null && ca !== null && ra - ca >= 3 ? "meta-better diff-good" : "";
      const cmpAesCls = ra !== null && ca !== null && ca - ra >= 3 ? "meta-better diff-good" : "";
      const refAesTxt = ra !== null ? `${Math.round(ra)}/100` : "—";
      const cmpAesTxt = ca !== null ? `${Math.round(ca)}/100` : "—";
      aestheticRow = `
        <tr>
          <td>Aesthetic</td>
          <td class="${refAesCls}">${escapeHtml(refAesTxt)}</td>
          <td class="${cmpAesCls}">${escapeHtml(cmpAesTxt)}</td>
        </tr>
      `;
    }

    let tasteRow = "";
    const hasRefTaste = typeof refMeta.taste_score === "number" && Number.isFinite(refMeta.taste_score) && refMeta.taste_score > 0;
    const hasCmpTaste = typeof compMeta.taste_score === "number" && Number.isFinite(compMeta.taste_score) && compMeta.taste_score > 0;
    if (hasRefTaste || hasCmpTaste) {
      const rt = hasRefTaste ? refMeta.taste_score : null;
      const ct = hasCmpTaste ? compMeta.taste_score : null;
      const refTasteCls = rt !== null && ct !== null && rt - ct >= 3 ? "meta-better diff-good" : "";
      const cmpTasteCls = rt !== null && ct !== null && ct - rt >= 3 ? "meta-better diff-good" : "";
      const refTasteTxt = rt !== null ? `${Math.round(rt)}/100` : "—";
      const cmpTasteTxt = ct !== null ? `${Math.round(ct)}/100` : "—";
      tasteRow = `
        <tr>
          <td>Taste Match</td>
          <td class="${refTasteCls}">${escapeHtml(refTasteTxt)}</td>
          <td class="${cmpTasteCls}">${escapeHtml(cmpTasteTxt)}</td>
        </tr>
      `;
    }

    let durationRow = "";
    if (typeof refMeta.duration === "number" || typeof compMeta.duration === "number") {
      durationRow = `
        <tr>
          <td>Duration</td>
          <td>${escapeHtml(formatDuration(refMeta.duration))}</td>
          <td>${escapeHtml(formatDuration(compMeta.duration))}</td>
        </tr>
      `;
    }

    const renderPeopleCellHtml = (m) => {
      const list = Array.isArray(m?.people) ? m.people : [];
      if (!list.length) return "";
      const seen = new Set();
      const chips = [];
      for (const p of list) {
        const name = String(p?.name || "").trim();
        const pid = String(p?.person_id || "").trim();
        if (!name) continue;
        const key = pid || name.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        const label = p?.is_priority ? `★ ${name}` : name;
        if (pid) {
          chips.push(
            `<button type="button" class="inspector-person-chip ${p?.is_priority ? "is-priority" : ""}" data-filter-person-id="${escapeHtml(pid)}" data-filter-person-name="${escapeHtml(name)}" title="Filter results by ${escapeHtml(name)}">${escapeHtml(label)}</button>`
          );
        } else {
          chips.push(`<span class="inspector-person-chip">${escapeHtml(label)}</span>`);
        }
      }
      return chips.length ? `<div class="inspector-people-chips">${chips.join("")}</div>` : "";
    };
    const renderXmpTagsCellHtml = (m) => {
      const tags = Array.isArray(m?.xmp_tags) ? m.xmp_tags : [];
      if (!tags.length) return "";
      const seen = new Set();
      const chips = [];
      for (const raw of tags) {
        const full = String(raw || "").trim();
        if (!full) continue;
        const leaf = full.includes("|") ? full.split("|").pop().trim() : full;
        if (!leaf) continue;
        const key = full.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        chips.push(
          `<span class="inspector-xmp-tag-chip" title="${escapeHtml(full)}">#${escapeHtml(leaf)}</span>`
        );
      }
      return chips.length ? `<div class="inspector-people-chips">${chips.join("")}</div>` : "";
    };
    const formatExprCell = (m) => {
      const parts = [];
      if (m?.any_smiling) parts.push("Smile");
      if (m?.any_mouth_open) parts.push("Mouth Open");
      if (m?.any_wink) parts.push("Wink");
      if (m?.any_eyes_closed) parts.push("Eyes Closed");
      return parts.length ? parts.join(" · ") : "—";
    };
    const formatGazePoseCell = (m) => {
      const parts = [];
      if (m?.any_looking_at_camera) parts.push("Eye Contact");
      else if (m?.any_looking_away) parts.push("Looking Away");
      const poseMap = { frontal: "Frontal", angled: "Angled", profile: "Profile" };
      const poseLbl = poseMap[String(m?.head_pose || "").toLowerCase()];
      if (poseLbl) parts.push(poseLbl);
      const portraitMap = { closeup: "Closeup", single: "Single", group: "Group" };
      const portLbl = portraitMap[String(m?.portrait_type || "").toLowerCase()];
      if (portLbl) parts.push(`Portrait: ${portLbl}`);
      return parts.length ? parts.join(" · ") : "—";
    };
    const formatExposureCell = (m) => {
      const map = {
        balanced: "Balanced",
        overexposed: "Overexposed",
        underexposed: "Underexposed",
        backlit: "Backlit",
      };
      return map[String(m?.exposure_status || "").toLowerCase()] || "—";
    };
    const formatHorizonCell = (m) => {
      if (m?.is_tilted_horizon !== true) return "—";
      const deg = Math.abs(Number(m?.horizon_tilt_deg || 0));
      return `Tilted ${deg.toFixed(1)}°`;
    };
    const formatClutterCell = (m) => {
      const raw = String(m?.clutter_type || "").trim().toLowerCase();
      if (!raw) return "—";
      const map = {
        screenshot: "Screenshot",
        document: "Document",
        meme: "Meme",
        pocket_shot: "Pocket Shot",
        motion_blur: "Motion Blur",
      };
      const lbl = map[raw] || raw.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
      const conf = Number(m?.clutter_confidence);
      if (Number.isFinite(conf) && conf > 0) {
        return `${lbl} (${Math.round(conf * 100)}%)`;
      }
      return lbl;
    };

    const refPeopleHtml = renderPeopleCellHtml(refMeta);
    const cmpPeopleHtml = renderPeopleCellHtml(compMeta);
    const peopleRow =
      refPeopleHtml || cmpPeopleHtml
        ? `
          <tr>
            <td>People</td>
            <td>${refPeopleHtml || "—"}</td>
            <td>${cmpPeopleHtml || "—"}</td>
          </tr>
        `
        : "";

    const refXmpTagsHtml = renderXmpTagsCellHtml(refMeta);
    const cmpXmpTagsHtml = renderXmpTagsCellHtml(compMeta);
    const xmpTagsRow =
      refXmpTagsHtml || cmpXmpTagsHtml
        ? `
          <tr>
            <td>XMP Tags</td>
            <td>${refXmpTagsHtml || "—"}</td>
            <td>${cmpXmpTagsHtml || "—"}</td>
          </tr>
        `
        : "";

    const refGazeStr = formatGazePoseCell(refMeta);
    const cmpGazeStr = formatGazePoseCell(compMeta);
    const gazeRow =
      refGazeStr !== "—" || cmpGazeStr !== "—"
        ? `
          <tr>
            <td>Gaze / Pose</td>
            <td>${escapeHtml(refGazeStr)}</td>
            <td>${escapeHtml(cmpGazeStr)}</td>
          </tr>
        `
        : "";

    const refExprStr = formatExprCell(refMeta);
    const cmpExprStr = formatExprCell(compMeta);
    const exprRow =
      refExprStr !== "—" || cmpExprStr !== "—"
        ? `
          <tr>
            <td>Expression</td>
            <td>${escapeHtml(refExprStr)}</td>
            <td>${escapeHtml(cmpExprStr)}</td>
          </tr>
        `
        : "";

    const refExposureStr = formatExposureCell(refMeta);
    const cmpExposureStr = formatExposureCell(compMeta);
    const exposureRow =
      refExposureStr !== "—" || cmpExposureStr !== "—"
        ? `
          <tr>
            <td>Exposure</td>
            <td>${escapeHtml(refExposureStr)}</td>
            <td>${escapeHtml(cmpExposureStr)}</td>
          </tr>
        `
        : "";

    const refHorizonStr = formatHorizonCell(refMeta);
    const cmpHorizonStr = formatHorizonCell(compMeta);
    const horizonRow =
      refHorizonStr !== "—" || cmpHorizonStr !== "—"
        ? `
          <tr>
            <td>Horizon</td>
            <td>${escapeHtml(refHorizonStr)}</td>
            <td>${escapeHtml(cmpHorizonStr)}</td>
          </tr>
        `
        : "";

    const refClutterStr = formatClutterCell(refMeta);
    const cmpClutterStr = formatClutterCell(compMeta);
    const clutterRow =
      refClutterStr !== "—" || cmpClutterStr !== "—"
        ? `
          <tr>
            <td>Clutter (AI)</td>
            <td>${escapeHtml(refClutterStr)}</td>
            <td>${escapeHtml(cmpClutterStr)}</td>
          </tr>
        `
        : "";

    let simRow = "";
    if (typeof compMeta.similarity === "number" || typeof refMeta.similarity === "number") {
      const simClass = typeof compMeta.similarity === "number"
        ? (compMeta.similarity >= 95 ? "diff-good" : compMeta.similarity >= 85 ? "diff-warn" : "diff-bad")
        : "";
      const refSim = typeof refMeta.similarity === "number" ? `${refMeta.similarity.toFixed(1)}%` : "100.0%";
      const cmpSim = typeof compMeta.similarity === "number" ? `${compMeta.similarity.toFixed(1)}%` : "100.0%";
      simRow = `
        <tr>
          <td>Match</td>
          <td>${refSim}</td>
          <td class="${simClass}">${cmpSim}</td>
        </tr>
      `;
    }

    const isSingle = metas.length < 2;
    let diffHtml = "";
    if (isAudioCompare) {
      const refBr = typeof refMeta.bitrate === "number" ? refMeta.bitrate : 0;
      const cmpBr = typeof compMeta.bitrate === "number" ? compMeta.bitrate : 0;
      const refBrCls = refBr && cmpBr ? (refBr > cmpBr ? "diff-good" : refBr < cmpBr ? "diff-warn" : "") : "";
      const cmpBrCls = refBr && cmpBr ? (cmpBr > refBr ? "diff-good" : cmpBr < refBr ? "diff-warn" : "") : "";

      const refSr = typeof refMeta.sample_rate === "number" ? refMeta.sample_rate : 0;
      const cmpSr = typeof compMeta.sample_rate === "number" ? compMeta.sample_rate : 0;
      const refSrCls = refSr && cmpSr ? (refSr > cmpSr ? "diff-good" : refSr < cmpSr ? "diff-warn" : "") : "";
      const cmpSrCls = refSr && cmpSr ? (cmpSr > refSr ? "diff-good" : cmpSr < refSr ? "diff-warn" : "") : "";

      const refLossless = Boolean(refMeta.lossless);
      const cmpLossless = Boolean(compMeta.lossless);
      const refCodecCls = refLossless && !cmpLossless ? "diff-good" : !refLossless && cmpLossless ? "diff-warn" : "";
      const cmpCodecCls = cmpLossless && !refLossless ? "diff-good" : !cmpLossless && refLossless ? "diff-warn" : "";

      diffHtml = `
        <div class="diff-card">
          <table class="diff-table">
            <thead>
              <tr>
                <th>Metric</th>
                <th><span class="compare-badge compare-badge-a">A</span>${refMeta.is_best ? " Best" : ""}</th>
                <th><span class="compare-badge compare-badge-b">B</span>${compMeta.is_best ? " Best" : ""}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Codec</td>
                <td class="${refCodecCls}">${escapeHtml(formatAudioCodec(refMeta))}</td>
                <td class="${cmpCodecCls}">${escapeHtml(formatAudioCodec(compMeta))}</td>
              </tr>
              <tr>
                <td>Bitrate</td>
                <td class="${refBrCls}">${escapeHtml(formatBitrate(refMeta.bitrate))}</td>
                <td class="${cmpBrCls}">${escapeHtml(formatBitrate(compMeta.bitrate))}</td>
              </tr>
              <tr>
                <td>Sample Rate</td>
                <td class="${refSrCls}">${escapeHtml(formatSampleRate(refMeta.sample_rate))}</td>
                <td class="${cmpSrCls}">${escapeHtml(formatSampleRate(compMeta.sample_rate))}</td>
              </tr>
              <tr>
                <td>Duration</td>
                <td>${escapeHtml(formatDuration(refMeta.duration))}</td>
                <td>${escapeHtml(formatDuration(compMeta.duration))}</td>
              </tr>
              <tr>
                <td>File Size</td>
                <td>${escapeHtml(formatBytes(refMeta.size))}</td>
                <td class="${sizeClass}">${escapeHtml(formatBytes(compMeta.size))}</td>
              </tr>
              <tr>
                <td>Modified</td>
                <td>${escapeHtml(formatDate(refMeta.mtime))}</td>
                <td>${escapeHtml(formatDate(compMeta.mtime))}</td>
              </tr>
              ${simRow}
            </tbody>
          </table>
        </div>
      `;
    } else if (isSingle) {
      const singleDurationRow = typeof refMeta.duration === "number"
        ? `<tr><td>Duration</td><td>${escapeHtml(formatDuration(refMeta.duration))}</td></tr>`
        : "";
      const singleQualityRow = typeof refMeta.quality_score === "number"
        ? `<tr><td>Quality</td><td>${escapeHtml(formatQuality(refMeta))}</td></tr>`
        : "";
      const singleAestheticRow = hasRefAes
        ? `<tr><td>Aesthetic</td><td>${Math.round(refMeta.aesthetic_score)}/100</td></tr>`
        : "";
      const singleTasteRow = hasRefTaste
        ? `<tr><td>Taste Match</td><td>${Math.round(refMeta.taste_score)}/100</td></tr>`
        : "";
      const singleSimRow = typeof refMeta.similarity === "number"
        ? `<tr><td>Match</td><td>${refMeta.similarity.toFixed(1)}%</td></tr>`
        : "";
      const singlePeopleRow = refPeopleHtml
        ? `<tr><td>People</td><td>${refPeopleHtml}</td></tr>`
        : "";
      const singleXmpTagsRow = refXmpTagsHtml
        ? `<tr><td>XMP Tags</td><td>${refXmpTagsHtml}</td></tr>`
        : "";
      const singleGazeRow =
        refGazeStr !== "—"
          ? `<tr><td>Gaze / Pose</td><td>${escapeHtml(refGazeStr)}</td></tr>`
          : "";
      const singleExprRow =
        refExprStr !== "—"
          ? `<tr><td>Expression</td><td>${escapeHtml(refExprStr)}</td></tr>`
          : "";
      const singleExposureRow =
        refExposureStr !== "—"
          ? `<tr><td>Exposure</td><td>${escapeHtml(refExposureStr)}</td></tr>`
          : "";
      const singleHorizonRow =
        refHorizonStr !== "—"
          ? `<tr><td>Horizon</td><td>${escapeHtml(refHorizonStr)}</td></tr>`
          : "";
      const singleClutterRow =
        refClutterStr !== "—"
          ? `<tr><td>Clutter (AI)</td><td>${escapeHtml(refClutterStr)}</td></tr>`
          : "";
      const devA = formatCompareDevelopCell(refMeta, cachedExifA);
      const singleDevelopRow = `<tr><td>Develop / Edits</td><td id="compare-develop-a" class="${devA.isEdited ? "diff-good" : ""}" title="${escapeHtml(devA.title)}">${escapeHtml(devA.text)}</td></tr>`;
      diffHtml = `
        <div class="diff-card">
          <table class="diff-table">
            <thead>
              <tr>
                <th>Metric</th>
                <th>Details</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Resolution</td>
                <td>${escapeHtml(formatRes(refMeta.resolution))}</td>
              </tr>
              <tr>
                <td>File Size</td>
                <td>${escapeHtml(formatBytes(refMeta.size))}</td>
              </tr>
              <tr>
                <td>Modified</td>
                <td>${escapeHtml(formatDate(refMeta.mtime))}</td>
              </tr>
              ${singleDevelopRow}
              ${singleDurationRow}
              ${singleQualityRow}
              ${singleAestheticRow}
              ${singleTasteRow}
              ${singleSimRow}
              ${singlePeopleRow}
              ${singleXmpTagsRow}
              ${singleGazeRow}
              ${singleExprRow}
              ${singleExposureRow}
              ${singleHorizonRow}
              ${singleClutterRow}
            </tbody>
            <tbody id="exif-diff-rows">
              <tr class="diff-section-row"><td colspan="2">EXIF Metadata</td></tr>
              <tr><td>EXIF</td><td style="color:var(--text-muted)">Loading EXIF...</td></tr>
            </tbody>
          </table>
        </div>
      `;
    } else {
      const devA = formatCompareDevelopCell(refMeta, cachedExifA);
      const devB = formatCompareDevelopCell(compMeta, cachedExifB);
      const devHighlight = devA.isEdited !== devB.isEdited;
      const devClsA = devHighlight ? (devA.isEdited ? "diff-good" : "diff-warn") : "";
      const devClsB = devHighlight ? (devB.isEdited ? "diff-good" : "diff-warn") : "";
      const developRow = `
        <tr>
          <td>Develop / Edits</td>
          <td id="compare-develop-a" class="${devClsA}" title="${escapeHtml(devA.title)}">${escapeHtml(devA.text)}</td>
          <td id="compare-develop-b" class="${devClsB}" title="${escapeHtml(devB.title)}">${escapeHtml(devB.text)}</td>
        </tr>
      `;
      diffHtml = `
        <div class="diff-card">
          <table class="diff-table">
            <thead>
              <tr>
                <th>Metric</th>
                <th><span class="compare-badge compare-badge-a">A</span>${refMeta.is_best ? " Best" : ""}</th>
                <th><span class="compare-badge compare-badge-b">B</span>${compMeta.is_best ? " Best" : ""}</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>Resolution</td>
                <td>${escapeHtml(formatRes(refMeta.resolution))}</td>
                <td class="${resClass}">${escapeHtml(formatRes(compMeta.resolution))}</td>
              </tr>
              <tr>
                <td>File Size</td>
                <td>${escapeHtml(formatBytes(refMeta.size))}</td>
                <td class="${sizeClass}">${escapeHtml(formatBytes(compMeta.size))}</td>
              </tr>
              <tr>
                <td>Modified</td>
                <td>${escapeHtml(formatDate(refMeta.mtime))}</td>
                <td>${escapeHtml(formatDate(compMeta.mtime))}</td>
              </tr>
              ${developRow}
              ${durationRow}
              ${qualityRow}
              ${aestheticRow}
              ${tasteRow}
              ${simRow}
              ${peopleRow}
              ${xmpTagsRow}
              ${gazeRow}
              ${exprRow}
              ${exposureRow}
              ${horizonRow}
              ${clutterRow}
            </tbody>
            <tbody id="exif-diff-rows">
              <tr class="diff-section-row"><td colspan="3">EXIF Metadata</td></tr>
              <tr><td>EXIF</td><td colspan="2" style="color:var(--text-muted)">Loading EXIF...</td></tr>
            </tbody>
          </table>
        </div>
      `;
    }

    const pathsHtml = `
      <div class="inspector-paths">
        <div><span class="compare-badge compare-badge-a">A</span> ${escapeHtml(refMeta.path)}</div>
        ${compMeta.path !== refMeta.path ? `<div><span class="compare-badge compare-badge-b">B</span> ${escapeHtml(compMeta.path)}</div>` : ""}
      </div>
    `;

    const isSearchLikeSet = Boolean(
      dupSet?.is_highlights || dupSet?.is_keyword_search || dupSet?.is_reverse
    );
    const canUseBNameOnA =
      compMeta.path !== refMeta.path &&
      refMeta.name !== compMeta.name &&
      !refMeta.is_protected;
    const { stem: stemB } = splitFilenameStemExt(compMeta.name);
    const { ext: extA } = splitFilenameStemExt(refMeta.name);
    const suggestedNameForA = `${stemB}${extA}`;
    const useBNameBtnHtml = isSearchLikeSet
      ? `<button type="button" class="btn btn-secondary btn-sm btn-use-b-name" id="insp-use-b-name" disabled title="Disabled in Search / Highlights modes to prevent accidental renames">Use B's Name on A</button>`
      : canUseBNameOnA
        ? `<button type="button" class="btn btn-secondary btn-sm btn-use-b-name" id="insp-use-b-name" title="Rename A to ${escapeHtml(suggestedNameForA)}">Use B's Name on A</button>`
        : "";

    const actionsHtml = `
      <div class="inspector-actions">
        <button class="btn btn-secondary btn-sm" id="insp-open-file">Open File</button>
        <button class="btn btn-secondary btn-sm" id="insp-open-folder">Show in Folder</button>
        <button class="btn btn-ghost btn-sm" id="insp-copy-path">Copy Path</button>
        ${useBNameBtnHtml}
      </div>
    `;

    const histogramHtml = !isAudioCompare && !isVideoPlay
      ? `
        <div class="inspector-histogram-row ${metas.length < 2 ? "is-single" : ""} ${this.showHistogram ? "" : "hidden"}" id="inspector-histogram-row">
          <div class="histogram-card">
            <div class="histogram-card-head">
              <span class="compare-badge compare-badge-a">A</span>
              <span class="exposure-badge" id="hist-badge-a">Analyzing&hellip;</span>
            </div>
            <canvas class="histogram-canvas" id="hist-canvas-a" width="256" height="84"></canvas>
          </div>
          ${metas.length >= 2 ? `
          <div class="histogram-card">
            <div class="histogram-card-head">
              <span class="compare-badge compare-badge-b">B</span>
              <span class="exposure-badge" id="hist-badge-b">Analyzing&hellip;</span>
            </div>
            <canvas class="histogram-canvas" id="hist-canvas-b" width="256" height="84"></canvas>
          </div>
          ` : ""}
        </div>
      `
      : "";

    const abActionBarHtml =
      !isSingle && compMeta.path && refMeta.path && compMeta.path !== refMeta.path
        ? `
          <div class="compare-ab-action-bar" id="compare-ab-action-bar" role="toolbar" aria-label="Compare A/B Quick Actions">
            <button type="button" class="btn btn-secondary btn-xs" id="insp-ab-prev-set" title="Jump to previous duplicate set">&larr; Prev Set</button>
            <button type="button" class="btn btn-secondary btn-xs" id="insp-ab-next-set" title="Jump to next duplicate set">Next Set &rarr;</button>
            <button type="button" class="btn btn-secondary btn-xs" id="insp-ab-keep-a" title="Keep A and mark B for cleanup (Key: 1)">1: Keep A</button>
            <button type="button" class="btn btn-secondary btn-xs" id="insp-ab-keep-b" title="Keep B and mark A for cleanup (Key: 2)">2: Keep B</button>
            <button type="button" class="btn btn-accent-soft btn-xs" id="insp-ab-winner" title="Mark Image A as Survey Winner">&#9733; Winner A</button>
            <button type="button" class="btn btn-secondary btn-xs" id="insp-ab-rate5" title="Set 5-Star XMP rating on Image A (Undo supported)">XMP A 5&#9733;</button>
            <button type="button" class="btn btn-ghost btn-xs" id="insp-ab-close" title="Close A/B Compare Inspector">Close</button>
          </div>
        `
        : "";

    this.bodyEl.innerHTML = visualHtml + histogramHtml + diffHtml + pathsHtml + actionsHtml + abActionBarHtml;
    this._applyZoomTransform();

    this.bodyEl.querySelector("#insp-ab-prev-set")?.addEventListener("click", () => {
      this.callbacks.onPrevSet?.();
    });
    this.bodyEl.querySelector("#insp-ab-next-set")?.addEventListener("click", () => {
      this.callbacks.onNextSet?.();
    });
    this.bodyEl.querySelector("#insp-ab-keep-a")?.addEventListener("click", () => {
      this.callbacks.onKeepSide?.("A", refMeta, compMeta);
    });
    this.bodyEl.querySelector("#insp-ab-keep-b")?.addEventListener("click", () => {
      this.callbacks.onKeepSide?.("B", refMeta, compMeta);
    });
    this.bodyEl.querySelector("#insp-ab-winner")?.addEventListener("click", () => {
      this.callbacks.onMarkWinner?.(refMeta, compMeta);
    });
    this.bodyEl.querySelector("#insp-ab-rate5")?.addEventListener("click", () => {
      this.callbacks.onQuickRate5?.(refMeta);
    });
    this.bodyEl.querySelector("#insp-ab-close")?.addEventListener("click", () => {
      this.callbacks.onCloseCompare?.();
    });

    // Bind 1-click Select A / Select B buttons
    this.bodyEl.querySelector("#insp-select-a")?.addEventListener("click", () => {
      if (!refMeta.is_protected) this.callbacks.onToggleSelect?.(refMeta.path);
    });
    this.bodyEl.querySelector("#insp-select-b")?.addEventListener("click", () => {
      if (!compMeta.is_protected) this.callbacks.onToggleSelect?.(compMeta.path);
    });

    // Bind clickable People filter chips in Inspector table
    this.bodyEl.querySelectorAll(".inspector-person-chip[data-filter-person-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.filterPersonId;
        const name = btn.dataset.filterPersonName || "";
        if (pid) this.callbacks.onFilterByPerson?.({ person_id: pid, name });
      });
    });

    // Bind quick action buttons (operate on B / active file, plus Use B's Name on A)
    this.bodyEl.querySelector("#insp-open-file")?.addEventListener("click", () => {
      this.callbacks.onOpen?.(compMeta.path, "file");
    });
    this.bodyEl.querySelector("#insp-open-folder")?.addEventListener("click", () => {
      this.callbacks.onOpen?.(compMeta.path, "folder");
    });
    this.bodyEl.querySelector("#insp-copy-path")?.addEventListener("click", () => {
      this.callbacks.onCopy?.(compMeta.path);
    });
    this.bodyEl.querySelector("#insp-use-b-name")?.addEventListener("click", () => {
      if (isSearchLikeSet) return;
      this.callbacks.onUseBNameOnA?.(refMeta, compMeta, suggestedNameForA);
    });

    // Bind synchronized Zoom & Pan on stages and compute Pixel-Diff / EXIF
    if (!isAudioCompare) {
      if (!isVideoPlay) {
        const wipeStage = this.bodyEl.querySelector("#wipe-stage");
        const diffStage = this.bodyEl.querySelector("#diff-stage");
        if (wipeStage) {
          this._bindWipeAndZoom(wipeStage);
          wipeStage.addEventListener("contextmenu", (e) => {
            e.preventDefault();
            this.callbacks.onContextMenu?.(e.clientX, e.clientY, compMeta.path);
          });
        } else if (diffStage) {
          this._bindPanAndZoom(diffStage);
          this._computePixelDiff(refUrl, compUrl, token);
          diffStage.addEventListener("contextmenu", (e) => {
            e.preventDefault();
            this.callbacks.onContextMenu?.(e.clientX, e.clientY, compMeta.path);
          });
        } else {
          this.bodyEl.querySelectorAll(".sbs-img-stage").forEach((stage, stageIdx) => {
            stage.addEventListener("contextmenu", (e) => {
              e.preventDefault();
              const targetPath = stageIdx === 0 ? refMeta.path : compMeta.path;
              this.callbacks.onContextMenu?.(e.clientX, e.clientY, targetPath);
            });
            this._bindPanAndZoom(stage);
          });
        }
        if (this.showHistogram) {
          this._scheduleHistograms(token);
        }
        if (this.showPeaking) {
          this._schedulePeaking(token);
        }
        if (this.showBlinkies) {
          this._scheduleBlinkies(token);
        }
        if (this.compositionMode !== "off") {
          this._renderCompositionOverlays();
        }
        if (this.showFaceOverlay && hasFaces) {
          this._scheduleFaceOverlays(token);
        }
        if (this.showAfPoints && this._hasAnyAfPoints()) {
          this._scheduleAfOverlays(token);
        }
      }

      // Load EXIF diff asynchronously (with cache)
      this._loadExifDiff(refMeta, compMeta, token);
    }
  }

  _scheduleFaceOverlays(token) {
    if (this._renderToken !== token || !this.showFaceOverlay || this.mode === "diff") return;
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role || this._faceDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showFaceOverlay) return;
        this._renderFaceOverlayFromImage(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _renderFaceOverlayFromImage(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const canvas = this.bodyEl.querySelector(`canvas.face-overlay[data-face-role="${role}"]`);
    if (!canvas) return;

    const meta = role === "B" ? this.metaB : this.metaA;
    const faces = this._getFacesForMeta(meta);
    drawFaceOverlayOnCanvas(canvas, img, faces);
    this._faceDrawnRoles.add(role);
  }

  _schedulePeaking(token) {
    if (this._renderToken !== token || !this.showPeaking || this.mode === "diff") return;
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role || this._peakingDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showPeaking) return;
        this._renderPeakingFromImage(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _renderPeakingFromImage(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const canvas = this.bodyEl.querySelector(`canvas.peaking-overlay[data-peaking-role="${role}"]`);
    if (!canvas) return;

    const maxDim = 640;
    const scale = Math.min(1, maxDim / Math.max(img.naturalWidth, img.naturalHeight));
    const w = Math.max(3, Math.round(img.naturalWidth * scale));
    const h = Math.max(3, Math.round(img.naturalHeight * scale));

    const off = document.createElement("canvas");
    off.width = w;
    off.height = h;
    const offCtx = off.getContext("2d", { willReadFrequently: true });
    if (!offCtx) return;

    let data;
    try {
      offCtx.drawImage(img, 0, 0, w, h);
      data = offCtx.getImageData(0, 0, w, h).data;
    } catch {
      return;
    }

    const gray = new Uint8Array(w * h);
    for (let i = 0, p = 0; i < data.length; i += 4, p++) {
      gray[p] = (data[i] * 77 + data[i + 1] * 150 + data[i + 2] * 29) >> 8;
    }

    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const outImg = ctx.createImageData(w, h);
    const out = outImg.data;
    const threshold = Number(this.peakingThreshold) || 115;
    const [pkR, pkG, pkB] = PEAKING_COLOR_PALETTE[this.peakingColor] || PEAKING_COLOR_PALETTE.green;

    for (let y = 1; y < h - 1; y++) {
      const rowPrev = (y - 1) * w;
      const rowCurr = y * w;
      const rowNext = (y + 1) * w;
      for (let x = 1; x < w - 1; x++) {
        const tl = gray[rowPrev + x - 1];
        const tc = gray[rowPrev + x];
        const tr = gray[rowPrev + x + 1];
        const ml = gray[rowCurr + x - 1];
        const mr = gray[rowCurr + x + 1];
        const bl = gray[rowNext + x - 1];
        const bc = gray[rowNext + x];
        const br = gray[rowNext + x + 1];

        const gx = -tl + tr - 2 * ml + 2 * mr - bl + br;
        const gy = -tl - 2 * tc - tr + bl + 2 * bc + br;
        const mag = Math.abs(gx) + Math.abs(gy);
        if (mag > threshold) {
          const idx = (rowCurr + x) * 4;
          out[idx] = pkR;
          out[idx + 1] = pkG;
          out[idx + 2] = pkB;
          out[idx + 3] = Math.min(245, 130 + ((mag - threshold) >> 1));
        }
      }
    }

    ctx.putImageData(outImg, 0, 0);
    this._peakingDrawnRoles.add(role);
  }

  _scheduleBlinkies(token) {
    if (this._renderToken !== token || !this.showBlinkies || this.mode === "diff") return;
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role || this._blinkiesDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showBlinkies) return;
        this._renderBlinkiesFromImage(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _renderBlinkiesFromImage(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const canvas = this.bodyEl.querySelector(`canvas.clipping-overlay[data-clipping-role="${role}"]`);
    if (!canvas) return;
    renderClippingBlinkies(img, canvas);
    this._blinkiesDrawnRoles.add(role);
  }

  _scheduleHistograms(token) {
    if (this._renderToken !== token || !this.showHistogram) return;
    if (this.mode === "diff") {
      if (this._diffImages && this._diffImages.token === token) {
        this._renderHistogramFromImage("A", this._diffImages.imgA, token);
        this._renderHistogramFromImage("B", this._diffImages.imgB, token);
      }
      return;
    }
    const imgs = this.bodyEl.querySelectorAll("img[data-hist-role]");
    imgs.forEach((img) => {
      const role = img.dataset.histRole;
      if (!role || this._histDrawnRoles.has(role)) return;
      const draw = () => {
        if (this._renderToken !== token || !this.showHistogram) return;
        this._renderHistogramFromImage(role, img, token);
      };
      if (img.complete && img.naturalWidth > 0) {
        draw();
      } else {
        img.addEventListener("load", draw, { once: true });
      }
    });
  }

  _renderHistogramFromImage(role, img, token) {
    if (this._renderToken !== token || !img || !img.naturalWidth || !img.naturalHeight) return;
    const roleLower = role.toLowerCase();
    const canvas = this.bodyEl.querySelector(`#hist-canvas-${roleLower}`);
    const badge = this.bodyEl.querySelector(`#hist-badge-${roleLower}`);
    if (!canvas) return;
    if (renderProHistogram(img, canvas, badge)) {
      this._histDrawnRoles.add(role);
    }
  }

  _loadImage(url) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.decoding = "async";
      img.addEventListener("load", () => resolve(img));
      img.addEventListener("error", () => reject(new Error("Image load failed")));
      img.src = url;
    });
  }

  async _computePixelDiff(refUrl, compUrl, token) {
    let imgA;
    let imgB;
    try {
      [imgA, imgB] = await Promise.all([
        this._loadImage(refUrl),
        refUrl === compUrl ? this._loadImage(refUrl) : this._loadImage(compUrl),
      ]);
    } catch {
      if (this._renderToken !== token) return;
      const badge = this.bodyEl.querySelector("#diff-info-badge");
      if (badge) {
        badge.textContent = "Diff preview unavailable";
        badge.classList.add("has-diff");
      }
      return;
    }

    if (this._renderToken !== token) return;
    this._diffImages = { token, imgA, imgB };
    if (this.showHistogram) {
      this._renderHistogramFromImage("A", imgA, token);
      this._renderHistogramFromImage("B", imgB, token);
    }
    const canvas = this.bodyEl.querySelector("#diff-canvas");
    const badge = this.bodyEl.querySelector("#diff-info-badge");
    if (!canvas) return;

    const rawW = Math.max(imgA.naturalWidth || 1, imgB.naturalWidth || 1);
    const rawH = Math.max(imgA.naturalHeight || 1, imgB.naturalHeight || 1);
    const maxDim = 1200;
    const scale = Math.max(rawW, rawH) > maxDim ? maxDim / Math.max(rawW, rawH) : 1;
    const w = Math.max(1, Math.round(rawW * scale));
    const h = Math.max(1, Math.round(rawH * scale));

    const offA = document.createElement("canvas");
    offA.width = w;
    offA.height = h;
    const ctxA = offA.getContext("2d", { willReadFrequently: true });
    ctxA.drawImage(imgA, 0, 0, w, h);

    const offB = document.createElement("canvas");
    offB.width = w;
    offB.height = h;
    const ctxB = offB.getContext("2d", { willReadFrequently: true });
    ctxB.drawImage(imgB, 0, 0, w, h);

    const dataA = ctxA.getImageData(0, 0, w, h).data;
    const dataB = ctxB.getImageData(0, 0, w, h).data;

    canvas.width = w;
    canvas.height = h;
    const ctxOut = canvas.getContext("2d");
    const outImg = ctxOut.createImageData(w, h);
    const out = outImg.data;

    const totalPixels = w * h;
    let changedPixels = 0;

    for (let p = 0; p < out.length; p += 4) {
      const rA = dataA[p];
      const gA = dataA[p + 1];
      const bA = dataA[p + 2];

      const rB = dataB[p];
      const gB = dataB[p + 1];
      const bB = dataB[p + 2];

      const dr = Math.abs(rA - rB);
      const dg = Math.abs(gA - gB);
      const db = Math.abs(bA - bB);
      const delta = dr > dg ? (dr > db ? dr : db) : (dg > db ? dg : db);

      if (delta <= 10) {
        const lum = (0.299 * rA + 0.587 * gA + 0.114 * bA) * 0.25;
        out[p] = lum;
        out[p + 1] = lum;
        out[p + 2] = lum;
        out[p + 3] = 255;
      } else {
        changedPixels++;
        if (delta <= 45) {
          // Cyan (subtle pixel delta)
          out[p] = 34;
          out[p + 1] = 211;
          out[p + 2] = 238;
        } else if (delta <= 110) {
          // Amber (moderate pixel delta)
          out[p] = 251;
          out[p + 1] = 191;
          out[p + 2] = 36;
        } else {
          // Magenta (strong pixel delta)
          out[p] = 244;
          out[p + 1] = 63;
          out[p + 2] = 165;
        }
        out[p + 3] = 255;
      }
    }

    ctxOut.putImageData(outImg, 0, 0);

    if (badge) {
      badge.classList.remove("is-identical", "has-diff");
      if (changedPixels === 0) {
        badge.textContent = "Identical pixels";
        badge.classList.add("is-identical");
      } else {
        const pct = (changedPixels / totalPixels) * 100;
        const pctStr = pct < 0.05 ? "<0.1" : pct.toFixed(1);
        badge.textContent = `Diff: ${pctStr}% pixels changed`;
        badge.classList.add("has-diff");
      }
    }
  }

  _updateDevelopHydration(refMeta, compMeta, refExif, cmpExif) {
    if (!this.bodyEl) return;
    const pillA = renderCompareEditPillHtml(refMeta, refExif);
    const pillB = renderCompareEditPillHtml(compMeta, cmpExif);

    this.bodyEl.querySelectorAll('[data-compare-edit-slot="A"]').forEach((slot) => {
      const inWipe = Boolean(slot.closest(".wipe-label"));
      slot.innerHTML = pillA ? (inWipe ? ` ${pillA}` : pillA) : "";
    });
    this.bodyEl.querySelectorAll('[data-compare-edit-slot="B"]').forEach((slot) => {
      const inWipe = Boolean(slot.closest(".wipe-label"));
      slot.innerHTML = pillB ? (inWipe ? ` ${pillB}` : pillB) : "";
    });

    const devA = formatCompareDevelopCell(refMeta, refExif);
    const devB = formatCompareDevelopCell(compMeta, cmpExif);
    const cellA = this.bodyEl.querySelector("#compare-develop-a");
    const cellB = this.bodyEl.querySelector("#compare-develop-b");
    if (cellA && cellB) {
      const highlight = devA.isEdited !== devB.isEdited;
      cellA.className = highlight ? (devA.isEdited ? "diff-good" : "diff-warn") : "";
      cellB.className = highlight ? (devB.isEdited ? "diff-good" : "diff-warn") : "";
      cellA.textContent = devA.text;
      cellA.title = devA.title;
      cellB.textContent = devB.text;
      cellB.title = devB.title;
    } else if (cellA) {
      cellA.className = devA.isEdited ? "diff-good" : "";
      cellA.textContent = devA.text;
      cellA.title = devA.title;
    }
  }

  async _loadExifDiff(refMeta, compMeta, token) {
    const [refExif, cmpExif] = await Promise.all([
      this._fetchExif(refMeta.path),
      compMeta.path === refMeta.path ? this._fetchExif(refMeta.path) : this._fetchExif(compMeta.path),
    ]);
    if (this._renderToken !== token) return;

    const isSingleSet = (this.currentSet?.metas?.length || 0) < 2;
    this._afDataByRole = {
      A: refExif || null,
      B: isSingleSet ? null : cmpExif || null,
    };
    this._syncAfButton();
    if (this.showAfPoints && this._hasAnyAfPoints()) {
      this._scheduleAfOverlays(token);
    }

    this._updateDevelopHydration(refMeta, compMeta, refExif, cmpExif);

    const tbody = this.bodyEl.querySelector("#exif-diff-rows");
    if (!tbody) return;

    const refHas = Boolean(refExif?.has_exif);
    const cmpHas = Boolean(cmpExif?.has_exif);
    const exifLostWarn = refHas && !cmpHas;

    const refStatus = refHas ? `<span class="diff-good">Present</span>` : `<span class="diff-warn">No EXIF</span>`;
    const cmpStatus = cmpHas
      ? `<span class="diff-good">Present</span>`
      : `<span class="${exifLostWarn ? "diff-warn" : ""}">No EXIF</span>`;

    const refCam = refExif?.camera || "—";
    const cmpCam = cmpExif?.camera || (exifLostWarn ? "No EXIF" : "—");
    const refDt = refExif?.datetime || "—";
    const cmpDt = cmpExif?.datetime || "—";
    const refExp = formatExposureSummary(refExif);
    const cmpExp = formatExposureSummary(cmpExif);

    const isSingle = (this.currentSet?.metas?.length || 0) < 2;
    if (isSingle) {
      const gpsSingleRow = hasValidGps(refExif)
        ? `
        <tr>
          <td>GPS</td>
          <td>${formatGpsCell(refExif)}</td>
        </tr>
        `
        : "";
      tbody.innerHTML = `
        <tr class="diff-section-row"><td colspan="2">EXIF Metadata</td></tr>
        <tr>
          <td>Status</td>
          <td>${refStatus}</td>
        </tr>
        <tr>
          <td>Camera</td>
          <td>${escapeHtml(refCam)}</td>
        </tr>
        <tr>
          <td>Taken</td>
          <td>${escapeHtml(refDt)}</td>
        </tr>
        <tr>
          <td>Shot</td>
          <td>${escapeHtml(refExp)}</td>
        </tr>
        ${gpsSingleRow}
      `;
      return;
    }

    const gpsRow = hasValidGps(refExif) || hasValidGps(cmpExif)
      ? `
      <tr>
        <td>GPS</td>
        <td>${formatGpsCell(refExif)}</td>
        <td>${formatGpsCell(cmpExif)}</td>
      </tr>
      `
      : "";

    tbody.innerHTML = `
      <tr class="diff-section-row"><td colspan="3">EXIF Metadata</td></tr>
      <tr>
        <td>Status</td>
        <td>${refStatus}</td>
        <td>${cmpStatus}</td>
      </tr>
      <tr>
        <td>Camera</td>
        <td>${escapeHtml(refCam)}</td>
        <td class="${exifLostWarn ? "diff-warn" : ""}">${escapeHtml(cmpCam)}</td>
      </tr>
      <tr>
        <td>Taken</td>
        <td>${escapeHtml(refDt)}</td>
        <td>${escapeHtml(cmpDt)}</td>
      </tr>
      <tr>
        <td>Shot</td>
        <td>${escapeHtml(refExp)}</td>
        <td>${escapeHtml(cmpExp)}</td>
      </tr>
      ${gpsRow}
    `;
  }

  _bindWheelZoom(stage) {
    stage.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
        this.setZoom(this.zoom * factor);
      },
      { passive: false }
    );
  }

  _bindPanAndZoom(stage) {
    this._bindWheelZoom(stage);
    let dragging = false;
    let lastX = 0;
    let lastY = 0;

    stage.addEventListener("pointerdown", (e) => {
      if (this.zoom <= 1) return;
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      stage.classList.add("panning");
      stage.setPointerCapture(e.pointerId);
    });
    stage.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      this.panX += e.clientX - lastX;
      this.panY += e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      this._applyZoomTransform();
    });
    stage.addEventListener("pointerup", () => {
      dragging = false;
      stage.classList.remove("panning");
    });
    stage.addEventListener("dblclick", () => {
      if (this.zoom > 1) this.resetZoom();
      else this.setZoom(2.5);
    });
  }

  _bindWipeAndZoom(stage) {
    this._bindWheelZoom(stage);
    const topLayer = stage.querySelector("#wipe-top-layer");
    const divider = stage.querySelector("#wipe-divider");
    const handle = stage.querySelector("#wipe-handle");

    let mode = null; // "wipe" | "pan"
    let lastX = 0;
    let lastY = 0;

    const updateWipe = (clientX) => {
      const rect = stage.getBoundingClientRect();
      if (rect.width <= 0) return;
      const pct = Math.max(2, Math.min(98, ((clientX - rect.left) / rect.width) * 100));
      this.wipePercent = pct;
      topLayer.style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
      divider.style.left = `${pct}%`;
    };

    stage.addEventListener("pointerdown", (e) => {
      const hitHandle = e.target === handle || handle?.contains(e.target);
      if (this.zoom > 1 && !hitHandle) {
        mode = "pan";
        lastX = e.clientX;
        lastY = e.clientY;
        stage.classList.add("panning");
      } else {
        mode = "wipe";
        updateWipe(e.clientX);
      }
      stage.setPointerCapture(e.pointerId);
    });

    stage.addEventListener("pointermove", (e) => {
      if (!mode || !stage.hasPointerCapture(e.pointerId)) return;
      if (mode === "wipe") {
        updateWipe(e.clientX);
      } else if (mode === "pan") {
        this.panX += e.clientX - lastX;
        this.panY += e.clientY - lastY;
        lastX = e.clientX;
        lastY = e.clientY;
        this._applyZoomTransform();
      }
    });

    stage.addEventListener("pointerup", () => {
      mode = null;
      stage.classList.remove("panning");
    });
  }
}
