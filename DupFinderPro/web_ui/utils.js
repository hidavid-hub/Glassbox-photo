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

// ---------------------------------------------------------------------------
// Zero-Build Lightweight i18n Engine (EN / DE / FR — v9.25.0)
// ---------------------------------------------------------------------------

export const UI_LANG_STORAGE_KEY = "glassbox_ui_lang";
export const SUPPORTED_UI_LANGS = ["en", "de", "fr"];

export const I18N_DICTIONARIES = {
  en: {
    "ws.session": "Session",
    "ws.library": "Library",
    "nav.results": "Results",
    "nav.dashboard": "Dashboard",
    "nav.vault": "Vault",
    "hdr.undo": "Undo",
    "hdr.redo": "Redo",
    "hdr.settings": "Settings",
    "settings.tab.general": "General",
    "settings.tab.culling": "Culling",
    "settings.tab.catalog": "Catalog",
    "settings.tab.ai": "AI",
    "settings.tab.about": "About",
    "settings.ui_language": "Interface Language",
    "lib.search_placeholder": "Search keywords, EXIF, faces, people, OCR (e.g. kid, eyecontact, <50mm, 2024, text:marathon)...",
    "lib.view.grid": "Grid",
    "lib.view.map": "Map",
    "lib.add_folder": "+ Add Folder",
    "lib.sync": "Sync Library",
    "lib.stack_similar": "Stack Similar",
    "lib.menu.ai": "AI & Culling ▾",
    "lib.menu.batch": "Import & Export ▾",
    "lib.menu.catalog": "Catalog ▾",
    "lib.highlights": "Highlights",
    "lib.rules": "Rules…",
    "lib.survey": "Survey Page",
    "lib.find_person": "Find Person",
    "lib.ask_vlm": "Ask VLM",
    "lib.scan_ocr": "Scan OCR",
    "lib.index_videos": "Index Videos",
    "lib.import_card": "💾 Import Card…",
    "lib.copy_folder": "Copy to Folder…",
    "lib.batch_rename": "Batch Rename…",
    "lib.photobook": "Photobook…",
    "lib.gallery_print": "Export Photos & Galleries…",
    "lib.check_session": "Check in Session",
    "lib.dt_import": "darktable Import",
    "lib.xmp_conflicts": "XMP Conflicts",
    "lib.edited_view": "Edited View",
    "lib.inspector": "Inspector",
    "lib.stack.visual": "Visual Similar",
    "lib.stack.burst": "Time-Burst Series",
    "sess.review": "Review Mode",
    "sess.compare_ab": "Compare A/B",
    "sess.compare_grid": "Compare Grid ({n})",
    "sess.clear_selection": "✕ Clear",
    "sess.survey": "Survey",
    "sess.check_library": "Check in Library",
    "sess.auto_tag": "Auto-Tag",
    "sess.trash": "Trash",
    "sess.quarantine": "Quarantine",
    "sess.vault": "Vault",
    "sess.hardlink": "Hardlink",
    "sess.filter.all": "All",
    "sess.filter.culling": "Culling ▾",
    "ctx.sec.view_cull": "View & Cull",
    "ctx.sec.metadata": "Metadata & GPS",
    "ctx.sec.tools": "Tools & File",
    "ctx.group.ai": "AI & Analysis",
    "ctx.group.file": "File & Organize",
    "ctx.open_file": "Open File",
    "ctx.compare_ab": "Compare A/B (Side-by-Side / Wipe)",
    "ctx.compare_n": "Compare A/B ({n} in Filmstrip)",
    "ctx.compare_n_grid": "Compare {n} Selected (Survey Grid)",
    "ctx.open_folder": "Open Containing Folder",
    "ctx.copy_path": "Copy Path",
    "ctx.rename_file": "Rename File…",
    "ctx.batch_rename": "Batch Rename…",
    "ctx.fix_exif_date": "Fix Date from EXIF / Video Metadata",
    "ctx.find_similar": "Find Similar Images…",
    "ctx.auto_tag": "Auto-Tag This Photo…",
    "ctx.identify_faces": "Assign / Train Faces…",
    "ctx.extract_ocr": "Extract Text (OCR)…",
    "ctx.edit_xmp": "Edit XMP Metadata…",
    "ctx.apply_xmp_tpl": "Apply XMP Template",
    "ctx.tpl_loading": "Loading templates…",
    "ctx.tpl_empty": "No templates saved yet",
    "ctx.tpl_error": "Could not load templates",
    "ctx.tpl_manage": "+ Manage Templates…",
    "ctx.assign_gps": "Assign GPS Location on Map…",
    "ctx.assign_gps_n": "Assign GPS Location ({n} photos)…",
    "ctx.vlm_caption": "Generate AI Captions (.xmp)…",
    "ctx.vlm_compare": "Compare Selected with Local VLM…",
    "ctx.add_album": "Add to Album…",
    "ctx.export_gallery": "Export Photos & Galleries…",
    "ctx.open_survey": "Open in Survey View…",
    "ctx.mark_winner": "★ Mark as Winner",
    "ctx.remove_winner": "Remove ★ Winner",
    "ctx.mark_rejected": "✕ Mark as Rejected",
    "ctx.remove_rejected": "Remove Rejected",
    "ctx.toggle_select": "Toggle Selection",
    "ctx.select_photo": "Select Photo",
    "ctx.deselect_photo": "Remove from Selection",
    "ctx.protected_locked": "Protected (Locked)",
    "export.modal_title": "Export",
    "export.subtitle": "Export ready-to-share photo files, a single offline web gallery, or a printable A4 contact sheet — originals stay 100% read-only.",
    "export.mode_label": "Export Format",
    "export.tab.files": "Photo Files (Web / Print)",
    "export.tab.gallery": "Offline Web Gallery (.html)",
    "export.tab.sheet": "Print Contact Sheet (A4)",
    "export.hint.files": "Export sRGB JPEG/WebP copies to a folder with GPS & serial numbers stripped, optional watermark, and Print DPI check.",
    "export.hint.gallery": "Single self-contained offline .html gallery with lightbox, keyboard navigation, and favorites export — no server needed.",
    "export.hint.sheet": "Print-ready A4 / Letter overview sheet with EXIF & star ratings (use browser Print → Save as PDF).",
    "export.btn.files": "Export Photo Files",
    "export.btn.gallery": "Create Offline Gallery",
    "export.btn.sheet": "Create Contact Sheet",
    "export.title_label": "Gallery / Contact Sheet Title",
    "export.open_browser": "Open in Browser",
    "export.open_folder": "Show in Folder",
    "export.open_export_folder": "Open Export Folder",
    "trip.showInGrid": "Show in Grid",
    "trip.dayGrid": "Grid ↗",
    "trip.showTripOnly": "Show Trip Only",
    "trip.showAll": "Show All",
    "trip.backToMap": "← Back to Map",
    "proofing.accept": "✓ Accept",
    "proofing.reject": "✕ Reject",
    "proofing.acceptAll": "Accept All",
    "proofing.rejectAll": "Reject All",
    "proofing.refreshVotes": "Refresh Votes",
    "proofing.copyLanUrl": "Copy LAN URL",
    "proofing.syncAccepted": "Sync Accepted → .xmp",
    "proofing.closePreview": "Close Preview",
    "proofing.liveHint": "Live while GlassBox Photo is open — restarting the app generates a fresh LAN port & QR code.",
    "gear.storageByYear": "Storage by Year",
    "gear.storageByFormat": "Storage by Format",
    "gear.topPeople": "Top People",
    "gear.cameraBodies": "Camera Bodies",
    "gear.lensPerformance": "Lens Performance Breakdown",
  },
  de: {
    "ws.session": "Sitzung",
    "ws.library": "Bibliothek",
    "nav.results": "Ergebnisse",
    "nav.dashboard": "Übersicht",
    "nav.vault": "Tresor",
    "hdr.undo": "Rückgängig",
    "hdr.redo": "Wiederholen",
    "hdr.settings": "Einstellungen",
    "settings.tab.general": "Allgemein",
    "settings.tab.culling": "Auswahl",
    "settings.tab.catalog": "Katalog",
    "settings.tab.ai": "KI",
    "settings.tab.about": "Über",
    "settings.ui_language": "Oberflächensprache",
    "lib.search_placeholder": "Suche nach Stichwörtern, EXIF, Gesichtern, Personen, OCR (z.B. <50mm, 2024, text:marathon)...",
    "lib.view.grid": "Raster",
    "lib.view.map": "Karte",
    "lib.add_folder": "+ Ordner",
    "lib.sync": "Synchronisieren",
    "lib.stack_similar": "Ähnliche stapeln",
    "lib.menu.ai": "KI & Auswahl ▾",
    "lib.menu.batch": "Import & Export ▾",
    "lib.menu.catalog": "Katalog ▾",
    "lib.highlights": "Highlights",
    "lib.rules": "Regeln…",
    "lib.survey": "Auswahl-Grid",
    "lib.find_person": "Person suchen",
    "lib.ask_vlm": "VLM fragen",
    "lib.scan_ocr": "OCR scannen",
    "lib.index_videos": "Videos indizieren",
    "lib.import_card": "💾 Karte importieren…",
    "lib.copy_folder": "In Ordner kopieren…",
    "lib.batch_rename": "Stapel-Umbenennung…",
    "lib.photobook": "Fotobuch…",
    "lib.gallery_print": "Fotos & Galerien exportieren…",
    "lib.check_session": "In Sitzung prüfen",
    "lib.dt_import": "darktable Import",
    "lib.xmp_conflicts": "XMP-Konflikte",
    "lib.edited_view": "Bearbeitet",
    "lib.inspector": "Inspektor",
    "lib.stack.visual": "Visuell ähnlich",
    "lib.stack.burst": "Serienbilder",
    "sess.review": "Prüfmodus",
    "sess.compare_ab": "A/B vergleichen",
    "sess.compare_grid": "Raster-Vergleich ({n})",
    "sess.clear_selection": "✕ Auswahl leeren",
    "sess.survey": "Auswahl-Grid",
    "sess.check_library": "In Bibliothek",
    "sess.auto_tag": "Auto-Tag",
    "sess.trash": "Papierkorb",
    "sess.quarantine": "Quarantäne",
    "sess.vault": "Tresor",
    "sess.hardlink": "Hardlink",
    "sess.filter.all": "Alle",
    "sess.filter.culling": "Auswahl ▾",
    "ctx.sec.view_cull": "Ansicht & Auswahl",
    "ctx.sec.metadata": "Metadaten & GPS",
    "ctx.sec.tools": "Werkzeuge & Datei",
    "ctx.group.ai": "KI & Analyse",
    "ctx.group.file": "Datei & Organisieren",
    "ctx.open_file": "Datei öffnen",
    "ctx.compare_ab": "A/B vergleichen (Nebeneinander / Wischen)",
    "ctx.compare_n": "A/B vergleichen ({n} im Filmstreifen)",
    "ctx.compare_n_grid": "{n} Ausgewählte vergleichen (Survey Grid)",
    "ctx.open_folder": "Ordner öffnen",
    "ctx.copy_path": "Pfad kopieren",
    "ctx.rename_file": "Umbenennen…",
    "ctx.batch_rename": "Stapel-Umbenennung…",
    "ctx.fix_exif_date": "Datum aus EXIF / Video-Metadaten korrigieren",
    "ctx.find_similar": "Ähnliche Bilder suchen…",
    "ctx.auto_tag": "Foto automatisch verschlagworten…",
    "ctx.identify_faces": "Gesichter zuweisen / trainieren…",
    "ctx.extract_ocr": "Text extrahieren (OCR)…",
    "ctx.edit_xmp": "XMP-Metadaten bearbeiten…",
    "ctx.apply_xmp_tpl": "XMP-Vorlage anwenden",
    "ctx.tpl_loading": "Lade Vorlagen…",
    "ctx.tpl_empty": "Noch keine Vorlagen gespeichert",
    "ctx.tpl_error": "Vorlagen konnten nicht geladen werden",
    "ctx.tpl_manage": "+ Vorlagen verwalten…",
    "ctx.assign_gps": "GPS auf Karte zuweisen…",
    "ctx.assign_gps_n": "GPS zuweisen ({n} Fotos)…",
    "ctx.vlm_caption": "KI-Bildbeschreibungen erzeugen (.xmp)…",
    "ctx.vlm_compare": "Auswahl mit lokalem VLM vergleichen…",
    "ctx.add_album": "Zu Album hinzufügen…",
    "ctx.export_gallery": "Fotos & Galerien exportieren…",
    "ctx.open_survey": "Im Auswahl-Grid öffnen…",
    "ctx.mark_winner": "★ Als Gewinner markieren",
    "ctx.remove_winner": "★ Gewinner entfernen",
    "ctx.mark_rejected": "✕ Als abgelehnt markieren",
    "ctx.remove_rejected": "Abgelehnt entfernen",
    "ctx.toggle_select": "Auswahl umschalten",
    "ctx.select_photo": "Foto auswählen",
    "ctx.deselect_photo": "Aus Auswahl entfernen",
    "ctx.protected_locked": "Geschützt (Gesperrt)",
    "export.modal_title": "Exportieren",
    "export.subtitle": "Fertige Bilddateien, eine einzelne Offline-Webgalerie oder einen druckbaren A4-Kontaktbogen erstellen — Originale bleiben 100% unangetastet.",
    "export.mode_label": "Export-Format",
    "export.tab.files": "Bilddateien (Web / Druck)",
    "export.tab.gallery": "Offline-Webgalerie (.html)",
    "export.tab.sheet": "Kontaktbogen (A4 / Druck)",
    "export.hint.files": "Exportiert sRGB-JPEG/WebP-Kopien in einen Ordner (GPS & Seriennr. entfernt, optionales Wasserzeichen, Druck-DPI-Check).",
    "export.hint.gallery": "Einzelne offline teilbare .html-Galerie mit Lightbox, Tastaturnavigation und Favoriten-Export — ohne Server.",
    "export.hint.sheet": "Druckfertige A4-Übersicht mit EXIF & Sternen (im Browser über Drucken → Als PDF speichern).",
    "export.btn.files": "Bilddateien exportieren",
    "export.btn.gallery": "Offline-Galerie erstellen",
    "export.btn.sheet": "Kontaktbogen erstellen",
    "export.title_label": "Titel für Galerie / Kontaktbogen",
    "export.open_browser": "Im Browser öffnen",
    "export.open_folder": "Im Ordner zeigen",
    "export.open_export_folder": "Export-Ordner öffnen",
    "trip.showInGrid": "Im Grid öffnen",
    "trip.dayGrid": "Grid ↗",
    "trip.showTripOnly": "Nur Trip",
    "trip.showAll": "Alle zeigen",
    "trip.backToMap": "← Zurück zur Karte",
    "proofing.accept": "✓ Annehmen",
    "proofing.reject": "✕ Ablehnen",
    "proofing.acceptAll": "Alle annehmen",
    "proofing.rejectAll": "Alle ablehnen",
    "proofing.refreshVotes": "Votes laden",
    "proofing.copyLanUrl": "LAN-URL kopieren",
    "proofing.syncAccepted": "Angenommene → .xmp",
    "proofing.closePreview": "Vorschau schließen",
    "proofing.liveHint": "Aktiv solange GlassBox Photo geöffnet ist — ein Neustart erzeugt einen neuen LAN-Port & QR-Code.",
    "gear.storageByYear": "Speicher nach Jahr",
    "gear.storageByFormat": "Speicher nach Format",
    "gear.topPeople": "Häufigste Personen",
    "gear.cameraBodies": "Kameragehäuse",
    "gear.lensPerformance": "Objektiv-Leistungsanalyse",
  },
  fr: {
    "ws.session": "Session",
    "ws.library": "Bibliothèque",
    "nav.results": "Résultats",
    "nav.dashboard": "Tableau de bord",
    "nav.vault": "Coffre",
    "hdr.undo": "Annuler",
    "hdr.redo": "Rétablir",
    "hdr.settings": "Paramètres",
    "settings.tab.general": "Général",
    "settings.tab.culling": "Tri",
    "settings.tab.catalog": "Catalogue",
    "settings.tab.ai": "IA",
    "settings.tab.about": "À propos",
    "settings.ui_language": "Langue de l'interface",
    "lib.search_placeholder": "Rechercher mots-clés, EXIF, visages, personnes, OCR (ex. <50mm, 2024, text:marathon)...",
    "lib.view.grid": "Grille",
    "lib.view.map": "Carte",
    "lib.add_folder": "+ Dossier",
    "lib.sync": "Synchroniser",
    "lib.stack_similar": "Empiler similaires",
    "lib.menu.ai": "IA & Tri ▾",
    "lib.menu.batch": "Import & Export ▾",
    "lib.menu.catalog": "Catalogue ▾",
    "lib.highlights": "Temps forts",
    "lib.rules": "Règles…",
    "lib.survey": "Grille de tri",
    "lib.find_person": "Trouver personne",
    "lib.ask_vlm": "Demander au VLM",
    "lib.scan_ocr": "Scanner OCR",
    "lib.index_videos": "Indexer vidéos",
    "lib.import_card": "💾 Importer carte…",
    "lib.copy_folder": "Copier vers dossier…",
    "lib.batch_rename": "Renommage par lot…",
    "lib.photobook": "Livre photo…",
    "lib.gallery_print": "Exporter photos & galeries…",
    "lib.check_session": "Vérifier en session",
    "lib.dt_import": "Import darktable",
    "lib.xmp_conflicts": "Conflits XMP",
    "lib.edited_view": "Vue éditée",
    "lib.inspector": "Inspecteur",
    "lib.stack.visual": "Similaires visuels",
    "lib.stack.burst": "Rafales temporelles",
    "sess.review": "Mode revue",
    "sess.compare_ab": "Comparer A/B",
    "sess.compare_grid": "Comparer grille ({n})",
    "sess.clear_selection": "✕ Effacer",
    "sess.survey": "Grille de tri",
    "sess.check_library": "Voir en bibliothèque",
    "sess.auto_tag": "Auto-Tag",
    "sess.trash": "Corbeille",
    "sess.quarantine": "Quarantaine",
    "sess.vault": "Coffre",
    "sess.hardlink": "Lien physique",
    "sess.filter.all": "Tous",
    "sess.filter.culling": "Tri ▾",
    "ctx.sec.view_cull": "Vue & Tri",
    "ctx.sec.metadata": "Métadonnées & GPS",
    "ctx.sec.tools": "Outils & Fichier",
    "ctx.group.ai": "IA & Analyse",
    "ctx.group.file": "Fichier & Organiser",
    "ctx.open_file": "Ouvrir le fichier",
    "ctx.compare_ab": "Comparer A/B (Côte à côte / Balayage)",
    "ctx.compare_n": "Comparer A/B ({n} dans le bandeau)",
    "ctx.compare_n_grid": "Comparer {n} sélectionnés (Grille Survey)",
    "ctx.open_folder": "Ouvrir le dossier",
    "ctx.copy_path": "Copier le chemin",
    "ctx.rename_file": "Renommer…",
    "ctx.batch_rename": "Renommage par lot…",
    "ctx.fix_exif_date": "Corriger la date (EXIF / Vidéo)",
    "ctx.find_similar": "Trouver des images similaires…",
    "ctx.auto_tag": "Auto-taguer cette photo…",
    "ctx.identify_faces": "Assigner / entraîner les visages…",
    "ctx.extract_ocr": "Extraire le texte (OCR)…",
    "ctx.edit_xmp": "Modifier métadonnées XMP…",
    "ctx.apply_xmp_tpl": "Appliquer modèle XMP",
    "ctx.tpl_loading": "Chargement des modèles…",
    "ctx.tpl_empty": "Aucun modèle enregistré",
    "ctx.tpl_error": "Impossible de charger les modèles",
    "ctx.tpl_manage": "+ Gérer les modèles…",
    "ctx.assign_gps": "Assigner GPS sur la carte…",
    "ctx.assign_gps_n": "Assigner GPS ({n} photos)…",
    "ctx.vlm_caption": "Générer légendes IA (.xmp)…",
    "ctx.vlm_compare": "Comparer la sélection avec VLM local…",
    "ctx.add_album": "Ajouter à l'album…",
    "ctx.export_gallery": "Exporter photos & galeries…",
    "ctx.open_survey": "Ouvrir en grille de tri…",
    "ctx.mark_winner": "★ Marquer comme gagnant",
    "ctx.remove_winner": "Retirer ★ gagnant",
    "ctx.mark_rejected": "✕ Marquer comme rejeté",
    "ctx.remove_rejected": "Retirer le rejet",
    "ctx.toggle_select": "Basculer la sélection",
    "ctx.select_photo": "Sélectionner la photo",
    "ctx.deselect_photo": "Retirer de la sélection",
    "ctx.protected_locked": "Protégé (Verrouillé)",
    "export.modal_title": "Exporter",
    "export.subtitle": "Exportez des fichiers photo prêts à partager, une galerie web hors-ligne ou une planche contact A4 — les originaux restent 100% intacts.",
    "export.mode_label": "Format d'export",
    "export.tab.files": "Fichiers photo (Web / Impression)",
    "export.tab.gallery": "Galerie web hors-ligne (.html)",
    "export.tab.sheet": "Planche contact (A4 / Impression)",
    "export.hint.files": "Exporte des copies sRGB JPEG/WebP dans un dossier (GPS et n° de série supprimés, filigrane optionnel, contrôle DPI).",
    "export.hint.gallery": "Page .html hors-ligne autonome avec visionneuse, navigation clavier et sélection de favoris — sans serveur.",
    "export.hint.sheet": "Planche contact A4 prête à imprimer avec EXIF et étoiles (Imprimer → Enregistrer en PDF).",
    "export.btn.files": "Exporter les fichiers photo",
    "export.btn.gallery": "Créer la galerie hors-ligne",
    "export.btn.sheet": "Créer la planche contact",
    "export.title_label": "Titre de la galerie / planche",
    "export.open_browser": "Ouvrir dans le navigateur",
    "export.open_folder": "Afficher dans le dossier",
    "export.open_export_folder": "Ouvrir le dossier d'export",
    "trip.showInGrid": "Afficher en grille",
    "trip.dayGrid": "Grille ↗",
    "trip.showTripOnly": "Trajet seul",
    "trip.showAll": "Tout afficher",
    "trip.backToMap": "← Retour carte",
    "proofing.accept": "✓ Accepter",
    "proofing.reject": "✕ Refuser",
    "proofing.acceptAll": "Tout accepter",
    "proofing.rejectAll": "Tout refuser",
    "proofing.refreshVotes": "Actualiser votes",
    "proofing.copyLanUrl": "Copier URL LAN",
    "proofing.syncAccepted": "Synchro acceptés → .xmp",
    "proofing.closePreview": "Fermer l'aperçu",
    "proofing.liveHint": "Actif tant que GlassBox Photo est ouvert — un redémarrage génère un nouveau port LAN et QR code.",
    "gear.storageByYear": "Stockage par année",
    "gear.storageByFormat": "Stockage par format",
    "gear.topPeople": "Personnes fréquentes",
    "gear.cameraBodies": "Boîtiers photo",
    "gear.lensPerformance": "Performance des objectifs",
  },
};

export function normalizeUiLanguage(lang) {
  const low = String(lang || "").trim().toLowerCase().slice(0, 2);
  return SUPPORTED_UI_LANGS.includes(low) ? low : "en";
}

export function getUiLanguage() {
  try {
    const saved = localStorage.getItem(UI_LANG_STORAGE_KEY);
    if (saved) return normalizeUiLanguage(saved);
  } catch {
    // ignore storage errors
  }
  return "en";
}

export function t(key, fallback = "", lang = null) {
  const eff = normalizeUiLanguage(lang || getUiLanguage());
  const dict = I18N_DICTIONARIES[eff] || I18N_DICTIONARIES.en;
  if (Object.prototype.hasOwnProperty.call(dict, key)) return dict[key];
  if (Object.prototype.hasOwnProperty.call(I18N_DICTIONARIES.en, key)) return I18N_DICTIONARIES.en[key];
  return fallback || key;
}

export function applyUiTranslations(root = document, lang = null) {
  const eff = normalizeUiLanguage(lang || getUiLanguage());
  if (!root || typeof root.querySelectorAll !== "function") return eff;
  try {
    if (root === document && document.documentElement) {
      document.documentElement.lang = eff;
    }
  } catch {
    // ignore
  }
  root.querySelectorAll("[data-i18n]").forEach((node) => {
    const key = node.getAttribute("data-i18n");
    if (!key) return;
    const translated = t(key, node.textContent || "", eff);
    if (translated) node.textContent = translated;
  });
  root.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    const key = node.getAttribute("data-i18n-placeholder");
    if (!key) return;
    const translated = t(key, node.getAttribute("placeholder") || "", eff);
    if (translated) node.setAttribute("placeholder", translated);
  });
  return eff;
}

export function setUiLanguage(lang, root = document) {
  const eff = normalizeUiLanguage(lang);
  try {
    localStorage.setItem(UI_LANG_STORAGE_KEY, eff);
  } catch {
    // ignore
  }
  return applyUiTranslations(root, eff);
}
