/**
 * DupFinder Pro v8.9.1 — Shared Stateless Frontend Utilities (Zero-Build ES Module)
 */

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

export function formatEta(etaSec) {
  const s = Number(etaSec);
  if (!Number.isFinite(s) || s <= 0) return "";
  const total = Math.ceil(s);
  if (total < 60) return `~${total}s`;
  const mins = Math.floor(total / 60);
  const rem = total % 60;
  if (mins < 60) return rem > 0 ? `~${mins}m ${rem}s` : `~${mins}m`;
  const hrs = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? `~${hrs}h ${remMins}m` : `~${hrs}h`;
}

export function formatVersionBadge(rawVersion) {
  const cleaned = String(rawVersion || "8.9.1").trim().replace(/^v+/i, "");
  return `v${cleaned || "8.9.1"}`;
}

export function splitFilenameStemExt(filename) {
  const name = String(filename || "");
  const dotIdx = name.lastIndexOf(".");
  if (dotIdx <= 0) {
    return { stem: name, ext: "" };
  }
  return { stem: name.slice(0, dotIdx), ext: name.slice(dotIdx) };
}

export function getFileBasename(path) {
  const raw = String(path || "").trim();
  if (!raw) return "";
  const parts = raw.split(/[/\\]/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : raw;
}

export function clampInspectorWidth(widthPx) {
  const n = Math.round(Number(widthPx));
  if (!Number.isFinite(n)) return 440;
  return Math.max(260, Math.min(1200, n));
}

export async function apiFetch(url, options = {}) {
  const opts = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  if (opts.body && typeof opts.body !== "string") {
    opts.body = JSON.stringify(opts.body);
  }
  const resp = await fetch(url, opts);
  const contentType = resp.headers.get("content-type") || "";
  const data = contentType.includes("application/json") ? await resp.json() : await resp.text();
  if (!resp.ok) {
    let rawDetail = data && (data.detail ?? data.error ?? data.message);
    if (Array.isArray(rawDetail)) {
      rawDetail = rawDetail
        .map((d) => (typeof d === "string" ? d : d?.msg || JSON.stringify(d)))
        .join("; ");
    } else if (rawDetail && typeof rawDetail === "object") {
      rawDetail = JSON.stringify(rawDetail);
    }
    const msg = String(rawDetail || `HTTP ${resp.status}`);
    throw new Error(msg);
  }
  return data;
}

export function showToast(message, type = "info", options = null) {
  const container = document.getElementById("toast-container");
  if (!container) return;

  const toast = document.createElement("div");
  toast.className = `toast ${type}`;

  const msgSpan = document.createElement("span");
  msgSpan.className = "toast-message";
  msgSpan.textContent = message;
  toast.appendChild(msgSpan);

  const hasAction = Boolean(options?.actionLabel && typeof options?.onAction === "function");
  let dismissed = false;
  let timerId = null;

  const dismiss = () => {
    if (dismissed) return;
    dismissed = true;
    if (timerId !== null) clearTimeout(timerId);
    toast.style.opacity = "0";
    toast.style.transition = "opacity 0.18s";
    setTimeout(() => toast.remove(), 200);
  };

  if (hasAction) {
    const actionBtn = document.createElement("button");
    actionBtn.type = "button";
    actionBtn.className = "toast-action-btn";
    actionBtn.textContent = String(options.actionLabel);
    actionBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      dismiss();
      options.onAction();
    });
    toast.appendChild(actionBtn);
  }

  container.appendChild(toast);
  const defaultDuration = hasAction ? 6500 : 3200;
  const durationMs =
    typeof options?.durationMs === "number" && options.durationMs > 0
      ? options.durationMs
      : defaultDuration;
  timerId = setTimeout(dismiss, durationMs);
}

export async function writeTextToClipboard(text) {
  const payload = String(text ?? "");
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(payload);
      return true;
    } catch {
      // Fall back to execCommand for PyWebView / WebView2 contexts
    }
  }
  const ta = document.createElement("textarea");
  ta.value = payload;
  ta.setAttribute("readonly", "");
  ta.style.position = "fixed";
  ta.style.top = "-9999px";
  ta.style.left = "-9999px";
  ta.style.opacity = "0";
  document.body.appendChild(ta);
  try {
    ta.focus();
    ta.select();
    ta.setSelectionRange(0, payload.length);
    return Boolean(document.execCommand("copy"));
  } catch {
    return false;
  } finally {
    document.body.removeChild(ta);
  }
}

export async function copyToClipboard(text) {
  const ok = await writeTextToClipboard(text);
  if (ok) {
    showToast("Path copied to clipboard.", "success");
  } else {
    showToast("Could not copy path.", "warning");
  }
}

export function formatBlinkTooltip(meta) {
  const faces = Array.isArray(meta?.faces) ? meta.faces : [];
  const closedFace = faces.find((f) => f && f.eyes_closed) || faces[0];
  if (closedFace && typeof closedFace.ear === "number" && Number.isFinite(closedFace.ear)) {
    return `Eyes Closed detected (EAR ${closedFace.ear.toFixed(2)})`;
  }
  return "Eyes Closed / Blink detected";
}

export function formatEyeFocusTooltip(meta) {
  if (typeof meta?.primary_eye_sharpness === "number" && Number.isFinite(meta.primary_eye_sharpness)) {
    return `Sharpest Eye Focus (Sharpness ${Math.round(meta.primary_eye_sharpness)})`;
  }
  return "Sharpest Eye Focus in set";
}

export function renderCatalogPillsHtml(meta, isGrid = false) {
  if (
    !meta?.lr_in_catalog &&
    !(typeof meta?.lr_collections === "number" && meta.lr_collections > 0) &&
    meta?.lr_virtual_copy !== true &&
    meta?.catalog_rejected !== true &&
    meta?.lr_published !== true &&
    meta?.is_published !== true &&
    meta?.is_stack_leader !== true &&
    meta?.lr_stack_leader !== true
  ) {
    return "";
  }
  const src = String(meta?.catalog_source || "").trim().toLowerCase();
  const prefix = src === "darktable" ? "DT" : src === "digikam" ? "DK" : "LR";
  const appLabel =
    prefix === "DT"
      ? "darktable"
      : prefix === "DK"
        ? "digiKam"
        : "Lightroom Classic";
  const cls = isGrid ? "grid-card-pill is-lr" : "pill pill-lr";
  const out = [];
  if (typeof meta.lr_rating === "number" && meta.lr_rating > 0) {
    const stars = Math.min(5, Math.max(1, Math.round(meta.lr_rating)));
    out.push(`<span class="${cls}" title="${appLabel} Rating (${stars}/5)">${prefix} &#9733;${stars}</span>`);
  }
  if (meta.lr_pick === 1) {
    out.push(`<span class="${cls} is-lr-pick" title="${appLabel} Pick Flag">${prefix} Pick</span>`);
  }
  if (meta.lr_edited === true) {
    out.push(`<span class="${cls} is-lr-edited" title="Edited in ${appLabel}">${prefix} Edited</span>`);
  }
  if (typeof meta.lr_collections === "number" && meta.lr_collections > 0) {
    out.push(`<span class="${cls} is-lr-col" title="In ${meta.lr_collections} ${appLabel} Collection(s)">${prefix} Col (${meta.lr_collections})</span>`);
  }
  if (meta.lr_virtual_copy === true) {
    out.push(`<span class="${cls} is-lr-vc" title="${appLabel} Virtual Copy">${prefix} VC</span>`);
  }
  if (meta.lr_published === true || meta.is_published === true) {
    out.push(`<span class="${cls} is-lr-pub" title="Published in ${appLabel} Published Services — strongly protected">${prefix} Pub</span>`);
  }
  if (meta.is_stack_leader === true || meta.lr_stack_leader === true) {
    const stackLabel = prefix === "DT" ? "DT Group" : "LR Stack";
    const stackTitle =
      prefix === "DT"
        ? "darktable Group Leader — protected in ranking"
        : "Lightroom Stack Leader — protected in ranking";
    out.push(`<span class="${cls} is-lr-stack" title="${stackTitle}">${stackLabel}</span>`);
  }
  if (meta.catalog_rejected === true) {
    out.push(`<span class="${cls} is-lr-rejected" title="Rejected in ${appLabel}">${prefix} Rejected</span>`);
  }
  return out.join("");
}

export function renderCurationPillsHtml(meta) {
  if (!meta) return "";
  const out = [];
  if (meta.is_blink === true) {
    out.push(`<span class="pill pill-blink" title="${escapeHtml(formatBlinkTooltip(meta))}">Eyes Closed</span>`);
  }
  if (meta.is_eye_focus === true) {
    out.push(`<span class="pill pill-eye-focus" title="${escapeHtml(formatEyeFocusTooltip(meta))}">Eye Focus</span>`);
  }
  if (meta.any_smiling === true) {
    out.push(`<span class="pill pill-smile" title="Smile detected (MediaPipe facial landmarks)">Smile</span>`);
  }
  if (meta.is_blurry === true) {
    out.push(`<span class="pill pill-blurry" title="Low sharpness detected (Soft / Blurry)">Soft / Blurry</span>`);
  }
  const catHtml = renderCatalogPillsHtml(meta, false);
  if (catHtml) out.push(catHtml);
  return out.join("");
}

export function extractXmpLeafTag(rawTag) {
  const cleaned = String(rawTag || "").trim();
  if (!cleaned) return "";
  const parts = cleaned
    .split(/[|>\/]/)
    .map((p) => p.trim())
    .filter(Boolean);
  return parts.length ? parts[parts.length - 1] : cleaned;
}

export function renderXmpTagPillsHtml(meta, isGrid = false) {
  const rawTags = Array.isArray(meta?.xmp_tags) ? meta.xmp_tags : [];
  if (!rawTags.length) return "";

  const uniqueLeaves = [];
  const seen = new Set();
  const fullList = [];
  for (const raw of rawTags) {
    const full = String(raw || "").trim();
    if (!full) continue;
    fullList.push(full);
    const leaf = extractXmpLeafTag(full);
    const key = leaf.toLowerCase();
    if (leaf && !seen.has(key)) {
      seen.add(key);
      uniqueLeaves.push({ leaf, full });
    }
  }
  if (!uniqueLeaves.length) return "";

  const cls = isGrid ? "grid-card-pill is-xmp-tag" : "pill pill-xmp-tag";
  const maxVisible = 2;
  const visible = uniqueLeaves.slice(0, maxVisible);
  const overflow = uniqueLeaves.length - visible.length;
  const out = visible.map(
    ({ leaf, full }) =>
      `<span class="${cls}" title="${escapeHtml(full)}">#${escapeHtml(leaf)}</span>`
  );
  if (overflow > 0) {
    const allTooltip = fullList.join(", ");
    out.push(
      `<span class="${cls} is-xmp-more" title="${escapeHtml(allTooltip)}">+${overflow}</span>`
    );
  }
  return out.join("");
}
