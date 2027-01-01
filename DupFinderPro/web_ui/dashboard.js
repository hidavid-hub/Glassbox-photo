/**
 * Dashboard Analytics Renderer (KPI Cards + Cloned Folders + Interactive Bar Charts)
 */
import { escapeHtml, formatBytes } from "./compare.js";
import { t } from "./utils.js";

let activeOverviewAuditTab = "backup";

function shortFolderLabel(folderPath) {
  const parts = String(folderPath || "").split(/[/\\]/).filter(Boolean);
  if (parts.length <= 2) return folderPath || "—";
  return `…/${parts.slice(-2).join("/")}`;
}

function splitPathNameDir(filePath) {
  const raw = String(filePath || "");
  const lastSep = Math.max(raw.lastIndexOf("/"), raw.lastIndexOf("\\"));
  if (lastSep < 0) return { name: raw || "—", dir: "" };
  return {
    name: raw.slice(lastSep + 1) || raw,
    dir: raw.slice(0, lastSep),
  };
}

function classifyHealthReason(reason) {
  const raw = String(reason || "").trim();
  const norm = raw.toLowerCase().replace(/[\s_-]+/g, "_");
  if (norm === "0_byte" || norm === "zero_byte" || norm === "empty" || norm === "empty_file") {
    return { label: "0-Byte", cls: "health-badge-zero" };
  }
  if (norm === "corrupt_image" || norm === "invalid_image") {
    return { label: "Corrupt Image", cls: "health-badge-corrupt" };
  }
  if (norm === "corrupt_video" || norm === "invalid_video") {
    return { label: "Corrupt Video", cls: "health-badge-corrupt" };
  }
  if (norm === "corrupt_audio" || norm === "invalid_audio") {
    return { label: "Corrupt Audio", cls: "health-badge-corrupt" };
  }
  if (norm === "unreadable" || norm === "permission_denied" || norm === "io_error") {
    return { label: "Unreadable", cls: "health-badge-unreadable" };
  }
  return { label: raw || "Unreadable", cls: "health-badge-unreadable" };
}

function normalizeAuditItems(rawList) {
  if (!Array.isArray(rawList)) return [];
  return rawList
    .map((item) => {
      if (typeof item === "string") {
        const p = item.trim();
        return p ? { path: p } : null;
      }
      if (item && typeof item === "object") {
        const p = String(item.path || item.file_path || item.filepath || "").trim();
        if (!p) return null;
        return {
          path: p,
          size: item.size,
        };
      }
      return null;
    })
    .filter(Boolean);
}

function buildCatalogAuditCardHtml(catalogAudit) {
  if (!catalogAudit || catalogAudit.connected !== true) {
    return { html: "", bodyHtml: "", openPaths: [], untrackedCount: 0, missingCount: 0, pillText: "", pillTone: "good", subtitle: "" };
  }
  const providerRaw = String(catalogAudit.provider || "").trim().toLowerCase();
  const providerLabel = providerRaw === "darktable"
    ? "darktable"
    : providerRaw === "digikam"
      ? "digiKam"
      : providerRaw === "lightroom"
        ? "Lightroom Classic"
        : "";
  const sidecarEditors = catalogAudit.sidecar_editors && typeof catalogAudit.sidecar_editors === "object"
    ? catalogAudit.sidecar_editors
    : null;
  const rtEditedCount = Number(sidecarEditors?.rawtherapee || 0);
  const artEditedCount = Number(sidecarEditors?.art || 0);
  const sidecarBadgeHtml =
    rtEditedCount > 0 || artEditedCount > 0
      ? `<span class="audit-counter-badge" title="Developed RawTherapee (.pp3) / ART (.arp) sidecars detected read-only">RT/ART Edited (${(rtEditedCount + artEditedCount).toLocaleString()})</span>`
      : "";

  const rawUntracked =
    catalogAudit.untracked ??
    catalogAudit.untracked_files ??
    catalogAudit.untracked_on_disk ??
    [];
  const rawMissing =
    catalogAudit.missing ??
    catalogAudit.missing_files ??
    catalogAudit.missing_on_disk ??
    [];

  const untrackedAll = normalizeAuditItems(rawUntracked);
  const missingAll = normalizeAuditItems(rawMissing);
  const untrackedCount = Number.isFinite(Number(catalogAudit.untracked_count))
    ? Number(catalogAudit.untracked_count)
    : untrackedAll.length;
  const missingCount = Number.isFinite(Number(catalogAudit.missing_count))
    ? Number(catalogAudit.missing_count)
    : missingAll.length;

  const visibleUntracked = untrackedAll.slice(0, 30);
  const visibleMissing = missingAll.slice(0, 30);
  const combined = [
    ...visibleUntracked.map((it) => ({ ...it, kind: "untracked" })),
    ...visibleMissing.map((it) => ({ ...it, kind: "missing" })),
  ];
  const openPaths = combined.map((it) => it.path);

  const isLoading = Boolean(catalogAudit.loading);
  const listHtml =
    untrackedCount === 0 && missingCount === 0
      ? `
        <div class="health-ok-banner catalog-audit-ok" role="status">
          <span class="health-ok-dot" aria-hidden="true"></span>
          <span>Scanned folders are 100% in sync with your catalog.</span>
        </div>
      `
      : `
        <div class="catalog-audit-list overview-audit-scroll-list">
          ${combined
            .map((item, idx) => {
              const { name, dir } = splitPathNameDir(item.path);
              const isUntracked = item.kind === "untracked";
              const badgeCls = isUntracked ? "audit-badge-untracked" : "audit-badge-missing";
              const badgeLabel = isUntracked ? "Untracked" : "Missing";
              return `
                <div class="catalog-audit-row" title="${escapeHtml(item.path)}">
                  <span class="audit-badge ${badgeCls}">${badgeLabel}</span>
                  <div class="catalog-audit-row-main">
                    <div class="catalog-audit-file-name">${escapeHtml(name)}</div>
                    <div class="catalog-audit-file-path">${escapeHtml(dir || item.path)}</div>
                  </div>
                  <button type="button" class="btn btn-secondary btn-xs catalog-audit-open-btn"
                          data-audit-open-folder="${idx}" ${item.path ? "" : "disabled"}
                          title="Open containing folder">
                    Open Folder
                  </button>
                </div>
              `;
            })
            .join("")}
        </div>
      `;

  const bodyHtml = `
    <div class="overview-audit-panel-inner catalog-audit-card" id="catalog-audit-card">
      <div class="overview-audit-toolbar">
        <div class="catalog-audit-counters">
          ${providerLabel ? `<span class="gear-card-badge">${escapeHtml(providerLabel)}</span>` : ""}
          <span class="audit-counter-badge is-untracked" title="Files on disk inside scanned folders not yet imported into your catalog">Untracked on Disk (${untrackedCount.toLocaleString()})</span>
          <span class="audit-counter-badge is-missing" title="Catalog entries whose files are missing on disk">Missing on Disk (${missingCount.toLocaleString()})</span>
          ${sidecarBadgeHtml}
        </div>
        <div class="overview-audit-actions">
          <button type="button" class="btn btn-secondary btn-xs" data-refresh-catalog-audit="1" data-audit-refresh="1" ${isLoading ? "disabled" : ""} title="Re-run Catalog vs. Disk sync audit">
            ${isLoading ? "Refreshing…" : "Refresh Audit"}
          </button>
        </div>
      </div>
      ${listHtml}
    </div>
  `;

  let pillText = "0 missing";
  let pillTone = "good";
  if (missingCount > 0 && untrackedCount > 0) {
    pillText = `${untrackedCount.toLocaleString()} untracked · ${missingCount.toLocaleString()} missing`;
    pillTone = "bad";
  } else if (missingCount > 0) {
    pillText = `${missingCount.toLocaleString()} missing`;
    pillTone = "bad";
  } else if (untrackedCount > 0) {
    pillText = `${untrackedCount.toLocaleString()} untracked`;
    pillTone = "warn";
  }

  return {
    html: bodyHtml,
    bodyHtml,
    openPaths,
    untrackedCount,
    missingCount,
    pillText,
    pillTone,
    subtitle: providerLabel ? `Connected to ${providerLabel}` : "Catalog sync status",
  };
}

function buildArchiveIntegrityCardHtml(integrityState) {
  if (!integrityState || typeof integrityState !== "object") {
    return { html: "", bodyHtml: "", issues: [], pillText: "", pillTone: "neutral", subtitle: "" };
  }
  const running = Boolean(integrityState.running);
  const processed = Number(integrityState.processed || 0);
  const total = Number(integrityState.total || 0);
  const totalOnline = Number(integrityState.total_online || 0);
  const scrubbed = Number(integrityState.scrubbed || 0);
  const unscrubbed = Number(integrityState.unscrubbed || 0);
  const okCnt = Number(integrityState.ok || 0);
  const bitrotCnt = Number(integrityState.suspected_bitrot || 0);
  const unreadableCnt = Number(integrityState.unreadable || 0);
  const zeroCnt = Number(integrityState.zero_byte || 0);
  const issues = Array.isArray(integrityState.issues) ? integrityState.issues.slice(0, 40) : [];
  const lastTs = Number(integrityState.last_scrubbed_at || 0);
  const lastStr = lastTs > 0
    ? new Date(lastTs * 1000).toLocaleString(undefined, {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "Never";

  const statusLine = running
    ? `Scrubbing online Library files… ${processed.toLocaleString()}${total > 0 ? ` / ${total.toLocaleString()}` : ""}`
    : `Last scrub: ${lastStr} · ${totalOnline.toLocaleString()} online Library file${totalOnline === 1 ? "" : "s"}`;

  const issueStatusBadge = (st) => {
    const s = String(st || "").toLowerCase();
    if (s === "suspected_bitrot") return { label: "Suspected Bit-Rot", cls: "health-badge-corrupt" };
    if (s === "zero_byte") return { label: "0-Byte", cls: "health-badge-zero" };
    return { label: "Unreadable", cls: "health-badge-unreadable" };
  };

  const issuesBodyHtml =
    issues.length > 0
      ? `
        <div class="catalog-audit-list overview-audit-scroll-list">
          ${issues
            .map((it, idx) => {
              const { name, dir } = splitPathNameDir(it.path);
              const badge = issueStatusBadge(it.status);
              return `
                <div class="health-issue-row">
                  <span class="health-badge ${badge.cls}">${escapeHtml(badge.label)}</span>
                  <div class="health-issue-info">
                    <div class="health-issue-name" title="${escapeHtml(it.path)}">${escapeHtml(name)}</div>
                    <div class="health-issue-dir" title="${escapeHtml(dir)}">${escapeHtml(shortFolderLabel(dir))}</div>
                  </div>
                  <button type="button" class="btn btn-accent-soft btn-xs" data-integrity-repair="${idx}" title="Restore from a healthy backup copy (SHA-256 verified, quarantines damaged file)">Repair from Backup…</button>
                  <button type="button" class="btn btn-secondary btn-xs" data-integrity-open-folder="${idx}" title="Open containing folder">Open Folder</button>
                </div>
              `;
            })
            .join("")}
        </div>
      `
      : scrubbed > 0
        ? `
          <div class="health-ok-banner" role="status">
            <span class="health-ok-dot" aria-hidden="true"></span>
            <span>No silent bit-rot or unreadable files detected across ${scrubbed.toLocaleString()} verified file${scrubbed === 1 ? "" : "s"}.</span>
          </div>
        `
        : `<div class="lib-facet-empty">Index folders in <strong>Library Mode</strong> and click <strong>Run Integrity Scrub</strong> to build xxHash64 baselines and guard against silent bit-rot.</div>`;

  const bodyHtml = `
    <div class="overview-audit-panel-inner">
      <div class="overview-audit-toolbar">
        <div class="set-card-subtitle">${escapeHtml(statusLine)}</div>
        <div class="integrity-card-actions">
          ${
            running
              ? `<button type="button" class="btn btn-danger btn-xs" data-integrity-cancel="1" title="Stop the running integrity scrub">Cancel Scrub</button>`
              : `
                <button type="button" class="btn btn-primary btn-xs" data-integrity-run="all" ${totalOnline === 0 ? "disabled" : ""} title="Re-hash all online Library files with xxHash64 to detect bit-rot or unreadable files">Run Integrity Scrub</button>
                <button type="button" class="btn btn-secondary btn-xs" data-integrity-run="unscrubbed" ${unscrubbed === 0 ? "disabled" : ""} title="Verify only Library files not scrubbed yet">Unchecked (${unscrubbed.toLocaleString()})</button>
              `
          }
          <button type="button" class="btn btn-ghost btn-xs" data-integrity-export="csv" ${scrubbed === 0 && issues.length === 0 ? "disabled" : ""} title="Export integrity scrub report as CSV">CSV</button>
          <button type="button" class="btn btn-ghost btn-xs" data-integrity-export="json" ${scrubbed === 0 && issues.length === 0 ? "disabled" : ""} title="Export integrity scrub report as JSON">JSON</button>
          <button type="button" class="btn btn-accent-soft btn-xs" data-integrity-export="html" title="Generate and open a printable offline Archive Health &amp; 3-2-1 Compliance HTML/PDF report">Health Report (.html)</button>
        </div>
      </div>
      <div class="integrity-kpi-strip">
        <span class="pill pill-meta">Verified OK: <strong>${okCnt.toLocaleString()}</strong></span>
        <span class="pill ${bitrotCnt > 0 ? "pill-danger" : "pill-meta"}">Suspected Bit-Rot: <strong>${bitrotCnt.toLocaleString()}</strong></span>
        <span class="pill ${unreadableCnt + zeroCnt > 0 ? "pill-warn" : "pill-meta"}">Unreadable / 0-Byte: <strong>${(unreadableCnt + zeroCnt).toLocaleString()}</strong></span>
        <span class="pill pill-meta">Unscrubbed: <strong>${unscrubbed.toLocaleString()}</strong></span>
      </div>
      ${issuesBodyHtml}
    </div>
  `;

  let pillText = "0 issues";
  let pillTone = "good";
  if (bitrotCnt > 0) {
    pillText = `${bitrotCnt.toLocaleString()} Bit-Rot`;
    pillTone = "bad";
  } else if (unreadableCnt + zeroCnt > 0) {
    pillText = `${(unreadableCnt + zeroCnt).toLocaleString()} Unreadable`;
    pillTone = "warn";
  } else if (running) {
    pillText = "Scrubbing…";
    pillTone = "info";
  }

  return { html: bodyHtml, bodyHtml, issues, pillText, pillTone, subtitle: statusLine };
}

function buildBackupAuditorCardHtml(backupState, activeScope = "important", syncStatus = null) {
  if (!backupState || typeof backupState !== "object") {
    return { html: "", bodyHtml: "", spofItems: [], pillText: "", pillTone: "neutral", subtitle: "" };
  }
  const scope = ["important", "winners", "all"].includes(String(activeScope || "").toLowerCase())
    ? String(activeScope).toLowerCase()
    : "important";
  const summary =
    backupState.summary && typeof backupState.summary === "object"
      ? backupState.summary
      : backupState;

  const redundantCount = Number(summary.redundant_count ?? summary.protected_count ?? 0);
  const redundantBytes = Number(summary.redundant_bytes ?? summary.protected_bytes ?? 0);
  const spofCount = Number(summary.spof_count ?? summary.single_drive_risk_count ?? 0);
  const spofBytes = Number(summary.spof_bytes ?? summary.single_drive_risk_bytes ?? 0);
  const unhashedCount = Number(summary.unhashed_count ?? 0);
  const drives = Array.isArray(summary.drives)
    ? summary.drives
    : Array.isArray(backupState.drives)
      ? backupState.drives
      : [];

  const rawSpofItems = Array.isArray(backupState.spof_items)
    ? backupState.spof_items
    : Array.isArray(backupState.items)
      ? backupState.items
      : [];
  const spofItems = rawSpofItems.slice(0, 15);

  const syncRunning = Boolean(syncStatus?.running);
  const syncDone = Number(syncStatus?.copied_count ?? syncStatus?.processed ?? syncStatus?.copied ?? 0);
  const syncTotal = Number(syncStatus?.total ?? 0);
  const syncProgressText = syncTotal > 0
    ? `Syncing… ${syncDone.toLocaleString()} / ${syncTotal.toLocaleString()}`
    : "Syncing missing photos…";

  const scopeLabels = [
    { key: "important", label: "Important (4★ / Winners / Picks)" },
    { key: "winners", label: "★ Winners" },
    { key: "all", label: "All Photos" },
  ];

  const scopePillsHtml = `
    <div class="segmented-control segmented-sm backup-scope-switcher" role="radiogroup" aria-label="3-2-1 Backup Audit Scope">
      ${scopeLabels
        .map(
          (s) => `
            <button
              type="button"
              class="seg-btn ${scope === s.key ? "active" : ""}"
              data-backup-scope="${escapeHtml(s.key)}"
              aria-pressed="${scope === s.key}"
              title="Audit 3-2-1 backup redundancy for ${escapeHtml(s.label)}"
            >${escapeHtml(s.label)}</button>
          `
        )
        .join("")}
    </div>
  `;

  const drivesHtml = drives.length
    ? `
      <div class="backup-drives-strip" aria-label="Indexed Drives">
        ${drives
          .map((d) => {
            const driveKey = String(d?.drive_key || d?.drive || d?.volume_key || "Drive");
            const isOnline =
              d?.is_offline !== undefined
                ? !Boolean(d.is_offline)
                : d?.online !== undefined
                  ? Boolean(d.online)
                  : true;
            const label = String(d?.label || "").trim();
            const count = Number(d?.file_count ?? d?.count ?? 0);
            const statusText = isOnline ? "Online" : "Offline";
            const dotHtml = isOnline
              ? `<span class="health-ok-dot" aria-hidden="true"></span>`
              : `<span class="backup-drive-offline-dot" aria-hidden="true">○</span>`;
            const titleText = `${driveKey} (${statusText})${label ? ` — ${label}` : ""} · ${count.toLocaleString()} files`;
            return `
              <span class="backup-drive-chip ${isOnline ? "is-online" : "is-offline"}" title="${escapeHtml(titleText)}">
                ${dotHtml}
                <strong class="backup-drive-chip-key">${escapeHtml(driveKey)}</strong>
                <span class="backup-drive-chip-sep" aria-hidden="true">·</span>
                <span>${escapeHtml(statusText)}</span>
                ${label ? `<span class="backup-drive-chip-sep" aria-hidden="true">·</span><span>${escapeHtml(label)}</span>` : ""}
                <span class="backup-drive-chip-sep" aria-hidden="true">·</span>
                <span class="backup-drive-chip-count">${count.toLocaleString()}</span>
              </span>
            `;
          })
          .join("")}
      </div>
    `
    : "";

  const formatReasons = (item) => {
    const badges = [];
    const seen = new Set();
    const pushBadge = (label, cls = "pill-meta") => {
      if (!label || seen.has(label)) return;
      seen.add(label);
      badges.push({ label, cls });
    };
    const rawReasons = Array.isArray(item?.reason_badges)
      ? item.reason_badges
      : Array.isArray(item?.reasons)
        ? item.reasons
        : [];
    for (const r of rawReasons) {
      const s = String(r || "").trim();
      const low = s.toLowerCase();
      if (!s) continue;
      if (low === "winner" || low.includes("winner")) {
        pushBadge("★ Winner", "pill-best");
      } else if (low === "pick" || low.includes("pick")) {
        pushBadge(s, "pill-sim");
      } else if (low === "album" || low.includes("album")) {
        pushBadge("Album", "pill-sim");
      } else if (low.includes("corrupt")) {
        pushBadge(s, "pill-danger");
      } else if (/^[45]★?$/.test(s) || low === "rating_5" || low === "5_star") {
        pushBadge(low.includes("4") ? "4★" : "5★", "pill-warn");
      } else if (low === "rating_4" || low === "4_star") {
        pushBadge("4★", "pill-warn");
      } else {
        pushBadge(s, "pill-meta");
      }
    }
    if (item?.is_winner || String(item?.survey_marks || "").toLowerCase() === "winner") {
      pushBadge("★ Winner", "pill-best");
    }
    const rating = Number(item?.xmp_rating || 0);
    if (rating >= 4) {
      pushBadge(`${rating}★`, "pill-warn");
    }
    if (item?.in_manual_album || item?.in_album || Number(item?.album_count || 0) > 0) {
      pushBadge("Album", "pill-sim");
    }
    if (item?.is_catalog_pick) {
      pushBadge("Catalog Pick", "pill-sim");
    }
    return badges;
  };

  const spofBodyHtml =
    spofItems.length > 0
      ? `
        <div class="catalog-audit-list overview-audit-scroll-list">
          ${spofItems
            .map((it, idx) => {
              const { name, dir } = splitPathNameDir(it.path || it.filename || "");
              const displayName = String(it.filename || name || "—");
              const driveKey = String(
                it.drive_key || it.drive || (Array.isArray(it.drives) && it.drives[0]) || "—"
              ).trim();
              const sizeStr = formatBytes(Number(it.size || 0));
              const reasonBadges = formatReasons(it);
              return `
                <div class="backup-spof-row">
                  <span class="backup-drive-badge" title="Drive ${escapeHtml(driveKey)}">${escapeHtml(driveKey)}</span>
                  <div class="backup-spof-info">
                    <div class="backup-spof-name" title="${escapeHtml(it.path || displayName)}">${escapeHtml(displayName)}</div>
                    <div class="backup-spof-path" title="${escapeHtml(dir)}">${escapeHtml(shortFolderLabel(dir))} · ${escapeHtml(sizeStr)}</div>
                  </div>
                  <div class="backup-spof-badges">
                    ${reasonBadges
                      .map((b) => `<span class="pill ${b.cls}">${escapeHtml(b.label)}</span>`)
                      .join("")}
                  </div>
                  <button type="button" class="btn btn-secondary btn-xs backup-spof-open-btn" data-backup-open-folder="${idx}" title="Open containing folder">Open Folder</button>
                </div>
              `;
            })
            .join("")}
        </div>
      `
      : redundantCount > 0
        ? `
          <div class="health-ok-banner" role="status">
            <span class="health-ok-dot" aria-hidden="true"></span>
            <span>All ${redundantCount.toLocaleString()} audited photo${redundantCount === 1 ? "" : "s"} in this scope are backed up on 2+ distinct drives.</span>
          </div>
        `
        : `<div class="lib-facet-empty">Index folders across 2+ drives in <strong>Library Mode</strong> and run <strong>Integrity Scrub</strong> to audit 3-2-1 backup redundancy.</div>`;

  const subtitleText = `${drives.length.toLocaleString()} drive${drives.length === 1 ? "" : "s"} indexed · ${redundantCount.toLocaleString()} protected · ${spofCount.toLocaleString()} single-drive risk`;

  const totalHealthFiles = Math.max(0, redundantCount + spofCount + unhashedCount);
  let healthBarHtml = "";
  if (totalHealthFiles > 0) {
    const protPct = Math.round((redundantCount / totalHealthFiles) * 100);
    const spofPct = Math.round((spofCount / totalHealthFiles) * 100);
    const unhPct = Math.max(0, 100 - protPct - spofPct);
    healthBarHtml = `
      <div class="backup-health-bar-wrap" aria-label="3-2-1 Archive Redundancy Distribution">
        <div class="backup-health-bar" role="img" title="Protected: ${protPct}% · SPOF: ${spofPct}% · Unhashed: ${unhPct}%">
          ${protPct > 0 ? `<div class="backup-health-seg is-protected" style="width:${protPct}%"></div>` : ""}
          ${spofPct > 0 ? `<div class="backup-health-seg is-spof" style="width:${spofPct}%"></div>` : ""}
          ${unhPct > 0 ? `<div class="backup-health-seg is-unhashed" style="width:${unhPct}%"></div>` : ""}
        </div>
        <div class="backup-health-legend">
          <span><i class="backup-health-dot is-protected" aria-hidden="true"></i>Protected ${protPct}%</span>
          <span><i class="backup-health-dot is-spof" aria-hidden="true"></i>Single-Drive Risk ${spofPct}%</span>
          <span><i class="backup-health-dot is-unhashed" aria-hidden="true"></i>Unhashed ${unhPct}%</span>
        </div>
      </div>
    `;
  }

  const bodyHtml = `
    <div class="overview-audit-panel-inner">
      <div class="overview-audit-toolbar backup-audit-toolbar">
        ${scopePillsHtml}
        <div class="integrity-card-actions">
          ${
            syncRunning
              ? `
                <span class="pill pill-sim">${escapeHtml(syncProgressText)}</span>
                <button type="button" class="btn btn-danger btn-xs" data-backup-cancel-sync="1" title="Stop copying missing backup files">Cancel Sync</button>
              `
              : `
                <button type="button" class="btn btn-primary btn-xs" data-backup-sync="1" ${spofCount === 0 ? "disabled" : ""} title="Copy single-drive risk photos to a secondary backup drive">Sync Missing to Backup Drive…</button>
                <button type="button" class="btn btn-secondary btn-xs" data-backup-refresh="1" title="Recalculate 3-2-1 backup redundancy across indexed drives">Refresh</button>
                <button type="button" class="btn btn-ghost btn-xs" data-backup-export="csv" title="Export single-drive risk report as CSV">Export CSV</button>
                <button type="button" class="btn btn-ghost btn-xs" data-backup-export="json" title="Export single-drive risk report as JSON">Export JSON</button>
                <button type="button" class="btn btn-accent-soft btn-xs" data-backup-health-report="1" title="Generate and open a printable offline Archive Health &amp; 3-2-1 Compliance HTML/PDF report">Health Report (.html)</button>
              `
          }
        </div>
      </div>
      ${healthBarHtml}
      <div class="integrity-kpi-strip">
        <span class="pill pill-best">Protected (2+ Drives): <strong>${redundantCount.toLocaleString()}</strong> (${escapeHtml(formatBytes(redundantBytes))})</span>
        <span class="pill ${spofCount > 0 ? "pill-warn" : "pill-meta"}">Single-Drive Risk (SPOF): <strong>${spofCount.toLocaleString()}</strong> (${escapeHtml(formatBytes(spofBytes))})</span>
        <span class="pill pill-meta">Unhashed: <strong>${unhashedCount.toLocaleString()}</strong></span>
        ${
          unhashedCount > 0
            ? `<button type="button" class="btn btn-secondary btn-xs" data-backup-scrub-unhashed="1" title="Compute xxHash64 baselines for unhashed Library files">Run Integrity Scrub (Unchecked)</button>`
            : ""
        }
      </div>
      ${drivesHtml}
      ${spofBodyHtml}
    </div>
  `;

  let pillText = "Protected";
  let pillTone = "good";
  if (spofCount > 0) {
    pillText = `${spofCount.toLocaleString()} SPOF`;
    pillTone = "warn";
  } else if (redundantCount === 0) {
    pillText = unhashedCount > 0 ? `${unhashedCount.toLocaleString()} unhashed` : "No drives";
    pillTone = "neutral";
  }

  return { html: bodyHtml, bodyHtml, spofItems, pillText, pillTone, subtitle: subtitleText };
}

export function renderDashboard(
  container,
  dashboardStats,
  summary,
  onFolderClick,
  onTypeClick,
  onSelectClonedFolder,
  onOpenHealthFolder,
  catalogAudit = null,
  onRefreshCatalogAudit = null,
  integrityOptions = null,
  overviewOptions = null,
  backupOptions = null
) {
  const source = overviewOptions?.source === "library" ? "library" : "session";
  const activeStats = source === "library" ? (overviewOptions?.libraryData || {}) : (dashboardStats || {});
  const spaceByFolder = activeStats?.space_by_folder || {};
  const spaceByType = activeStats?.space_by_type || {};
  const folderMeta = activeStats?.folder_meta || {};
  const libSummary = activeStats?.summary || {};
  const clonedFolders = Array.isArray(activeStats?.cloned_folders)
    ? activeStats.cloned_folders
    : [];
  const healthIssues = Array.isArray(activeStats?.health_issues)
    ? activeStats.health_issues
    : [];

  const folderEntries = Object.entries(spaceByFolder)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 10);
  const typeEntries = Object.entries(spaceByType)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 10);

  const hasScanAnalytics =
    source === "library"
      ? Boolean(activeStats?.has_data || Number(libSummary.total_items || 0) > 0 || folderEntries.length || typeEntries.length)
      : Boolean(
          summary.totalSets ||
          folderEntries.length ||
          typeEntries.length ||
          clonedFolders.length ||
          healthIssues.length
        );

  const sourceMetaHtml =
    source === "library"
      ? `<div class="gear-source-meta">
           <span class="gear-meta-pill"><strong>${Number(libSummary.total_items || 0).toLocaleString()}</strong> indexed</span>
           <span class="gear-meta-pill"><strong>${escapeHtml(formatBytes(Number(libSummary.total_bytes || 0)))}</strong> total</span>
         </div>`
      : `<div class="gear-source-meta">
           <span class="gear-meta-pill"><strong>${Number(summary.totalSets || 0).toLocaleString()}</strong> sets</span>
           <span class="gear-meta-pill"><strong>${escapeHtml(formatBytes(Number(summary.totalWastedSpace || 0)))}</strong> reclaimable</span>
         </div>`;

  const sourceSwitcherHtml =
    typeof overviewOptions?.onSourceChange === "function"
      ? `
        <div class="optlab-source-bar">
          <div class="overview-source-left">
            <span class="optlab-source-label">Overview Source</span>
            <div class="segmented-control segmented-sm" role="radiogroup" aria-label="Dashboard Overview Source">
              <button type="button" class="seg-btn ${source === "session" ? "active" : ""}" data-dash-overview-source="session" aria-pressed="${source === "session"}" title="Show analytics for the active Session duplicate scan">Current Scan</button>
              <button type="button" class="seg-btn ${source === "library" ? "active" : ""}" data-dash-overview-source="library" aria-pressed="${source === "library"}" title="Show analytics across your entire persistent Library archive">Full Library Archive</button>
            </div>
          </div>
          ${hasScanAnalytics ? sourceMetaHtml : ""}
        </div>
      `
      : "";

  const bindSourceSwitcher = () => {
    container.querySelectorAll("[data-dash-overview-source]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.dashOverviewSource === "library" ? "library" : "session";
        if (next !== source) overviewOptions?.onSourceChange?.(next);
      });
    });
  };

  const auditView = buildCatalogAuditCardHtml(catalogAudit);
  const integrityView = buildArchiveIntegrityCardHtml(integrityOptions?.state || null);
  const backupView = buildBackupAuditorCardHtml(
    backupOptions?.state || null,
    backupOptions?.scope || "important",
    backupOptions?.syncStatus || null
  );

  const visibleHealthIssues = healthIssues.slice(0, 50);
  const healthBodyHtml = `
    <div class="overview-audit-panel-inner">
      ${
        healthIssues.length
          ? `
            <div class="health-list overview-audit-scroll-list">
              ${visibleHealthIssues
                .map((item, idx) => {
                  const path = String(item?.path || "");
                  const { name, dir } = splitPathNameDir(path);
                  const badge = classifyHealthReason(item?.reason);
                  const detail = String(item?.detail || "").trim();
                  const sizeNum = Number(item?.size);
                  const sizeLabel = Number.isFinite(sizeNum) && sizeNum >= 0 ? formatBytes(sizeNum) : "";
                  const titleText = detail ? `${path} — ${detail}` : path;
                  return `
                    <div class="health-row" title="${escapeHtml(titleText)}">
                      <span class="health-badge ${badge.cls}">${escapeHtml(badge.label)}</span>
                      <div class="health-row-main">
                        <div class="health-file-name">${escapeHtml(name)}</div>
                        <div class="health-file-path">${escapeHtml(dir || path)}${detail ? ` &middot; ${escapeHtml(detail)}` : ""}</div>
                      </div>
                      ${sizeLabel ? `<span class="health-file-size">${escapeHtml(sizeLabel)}</span>` : ""}
                      <button type="button" class="btn btn-secondary btn-xs health-open-btn"
                              data-health-open-folder="${idx}" ${path ? "" : "disabled"}
                              title="Open containing folder">
                        Open Folder
                      </button>
                    </div>
                  `;
                })
                .join("")}
            </div>
          `
          : `
            <div class="health-ok-banner" role="status">
              <span class="health-ok-dot" aria-hidden="true"></span>
              <span>All scanned files are healthy &mdash; 0 corrupt or 0-byte files detected.</span>
            </div>
          `
      }
    </div>
  `;

  // Priority-ordered Archive Safety & Audits tabs
  const auditTabs = [];
  if (backupView.html) {
    auditTabs.push({
      id: "backup",
      label: "3-2-1 Backup & Redundancy",
      helpTitle: "3-2-1 Backup Auditor",
      helpBody: "Checks whether your favorite photos (4★+, ★ Winners, Albums) are safely stored on at least 2 different drives. Even unplugged USB backup drives still count as a second copy.",
      pillText: backupView.pillText,
      pillTone: backupView.pillTone,
      subtitle: backupView.subtitle,
      bodyHtml: backupView.bodyHtml,
    });
  }
  if (integrityView.html) {
    auditTabs.push({
      id: "integrity",
      label: "Integrity & Bit-Rot Watch",
      helpTitle: "Archive Integrity & Bit-Rot Watch",
      helpBody: "Creates a digital fingerprint for every photo and checks it later so you can catch silent hard-drive damage or broken files before memories are lost.",
      pillText: integrityView.pillText,
      pillTone: integrityView.pillTone,
      subtitle: integrityView.subtitle,
      bodyHtml: integrityView.bodyHtml,
    });
  }
  if (auditView.html) {
    auditTabs.push({
      id: "catalog",
      label: "Catalog vs. Disk Audit",
      helpTitle: "Catalog vs. Disk Audit",
      helpBody: "Compares your Lightroom, darktable, or digiKam catalog against your real folders on disk to find photos that are missing from your catalog or no longer on your drive.",
      pillText: auditView.pillText,
      pillTone: auditView.pillTone,
      subtitle: auditView.subtitle,
      bodyHtml: auditView.bodyHtml,
    });
  }
  if (hasScanAnalytics || healthIssues.length > 0) {
    auditTabs.push({
      id: "health",
      label: "Corrupt & 0-Byte Files",
      helpTitle: "Archive Health",
      helpBody: "Finds broken, unreadable, or empty (0-byte) photo files in your folders so you can repair or replace them from a backup.",
      pillText: healthIssues.length > 0
        ? `${healthIssues.length.toLocaleString()} issue${healthIssues.length === 1 ? "" : "s"}`
        : "0 issues",
      pillTone: healthIssues.length > 0 ? "bad" : "good",
      subtitle: healthIssues.length > 0
        ? `${healthIssues.length.toLocaleString()} file${healthIssues.length === 1 ? "" : "s"} require attention`
        : "All scanned files are readable and non-empty",
      bodyHtml: healthBodyHtml,
    });
  }

  if (auditTabs.length > 0 && !auditTabs.some((tab) => tab.id === activeOverviewAuditTab)) {
    activeOverviewAuditTab = auditTabs[0].id;
  }

  const buildAuditHubHtml = () => {
    if (!auditTabs.length) return "";
    const activeTabObj = auditTabs.find((tab) => tab.id === activeOverviewAuditTab) || auditTabs[0];
    return `
      <section class="dash-card overview-audit-hub" aria-label="Archive Safety and Audits">
        <div class="overview-audit-hub-header">
          <div class="gear-card-title-group">
            <h3>Archive Safety &amp; Audits</h3>
            <span class="set-card-subtitle">${escapeHtml(activeTabObj.subtitle || "")}</span>
          </div>
          <div class="overview-audit-tabs" role="tablist" aria-label="Archive Safety Audit Sections">
            ${auditTabs
              .map((tab) => {
                const isActive = tab.id === activeTabObj.id;
                return `
                  <button
                    type="button"
                    role="tab"
                    class="overview-audit-tab ${isActive ? "active" : ""}"
                    data-overview-audit-tab="${escapeHtml(tab.id)}"
                    aria-selected="${isActive ? "true" : "false"}"
                    data-help-title="${escapeHtml(tab.helpTitle)}"
                    data-help-body="${escapeHtml(tab.helpBody)}"
                  >
                    <span class="overview-audit-tab-label">${escapeHtml(tab.label)}</span>
                    <span class="overview-audit-tab-pill is-${escapeHtml(tab.pillTone)}">${escapeHtml(tab.pillText)}</span>
                  </button>
                `;
              })
              .join("")}
          </div>
        </div>
        <div class="overview-audit-hub-body" role="tabpanel">
          ${activeTabObj.bodyHtml}
        </div>
      </section>
    `;
  };

  const bindIntegrityEvents = (root = container) => {
    root.querySelectorAll("[data-integrity-run]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const onlyUnscrubbed = btn.dataset.integrityRun === "unscrubbed";
        integrityOptions?.onRunScrub?.({ onlyUnscrubbed });
      });
    });
    root.querySelectorAll("[data-integrity-cancel]").forEach((btn) => {
      btn.addEventListener("click", () => integrityOptions?.onCancelScrub?.());
    });
    root.querySelectorAll("[data-integrity-export]").forEach((btn) => {
      btn.addEventListener("click", () => integrityOptions?.onExportReport?.(btn.dataset.integrityExport));
    });
    root.querySelectorAll("[data-integrity-repair]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.integrityRepair);
        const item = integrityView.issues[idx];
        if (item?.path) integrityOptions?.onRepairIssue?.(item);
      });
    });
    root.querySelectorAll("[data-integrity-open-folder]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.integrityOpenFolder);
        const item = integrityView.issues[idx];
        if (item?.path) onOpenHealthFolder?.(item.path);
      });
    });
  };

  const bindBackupEvents = (root = container) => {
    root.querySelectorAll("[data-backup-scope]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextScope = btn.dataset.backupScope;
        if (nextScope) backupOptions?.onScopeChange?.(nextScope);
      });
    });
    root.querySelectorAll("[data-backup-scrub-unhashed]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (typeof backupOptions?.onScrubUnhashed === "function") {
          backupOptions.onScrubUnhashed();
        } else {
          integrityOptions?.onRunScrub?.({ onlyUnscrubbed: true });
        }
      });
    });
    root.querySelectorAll("[data-backup-sync]").forEach((btn) => {
      btn.addEventListener("click", () => backupOptions?.onSyncMissing?.());
    });
    root.querySelectorAll("[data-backup-cancel-sync]").forEach((btn) => {
      btn.addEventListener("click", () => backupOptions?.onCancelSync?.());
    });
    root.querySelectorAll("[data-backup-refresh]").forEach((btn) => {
      btn.addEventListener("click", () => backupOptions?.onRefresh?.());
    });
    root.querySelectorAll("[data-backup-export]").forEach((btn) => {
      btn.addEventListener("click", () => backupOptions?.onExport?.(btn.dataset.backupExport));
    });
    root.querySelectorAll("[data-backup-health-report]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (typeof backupOptions?.onExportHealthReport === "function") {
          backupOptions.onExportHealthReport();
        } else {
          integrityOptions?.onExportReport?.("html");
        }
      });
    });
    root.querySelectorAll("[data-backup-open-folder]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.backupOpenFolder);
        const item = backupView.spofItems[idx];
        if (item?.path) onOpenHealthFolder?.(item.path);
      });
    });
  };

  const bindCatalogAndHealthEvents = (root = container) => {
    root.querySelectorAll("[data-refresh-catalog-audit], [data-audit-refresh]").forEach((btn) => {
      btn.addEventListener("click", () => onRefreshCatalogAudit?.());
    });
    root.querySelectorAll("[data-audit-open-folder]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.auditOpenFolder);
        const p = auditView.openPaths[idx];
        if (p) onOpenHealthFolder?.(p);
      });
    });
    root.querySelectorAll("[data-health-open-folder]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.healthOpenFolder);
        const entry = visibleHealthIssues[idx];
        if (entry?.path) onOpenHealthFolder?.(entry.path);
      });
    });
  };

  const bindAuditHubEvents = () => {
    const hubEl = container.querySelector(".overview-audit-hub");
    if (!hubEl) return;
    bindIntegrityEvents(hubEl);
    bindBackupEvents(hubEl);
    bindCatalogAndHealthEvents(hubEl);

    hubEl.querySelectorAll("[data-overview-audit-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.dataset.overviewAuditTab;
        if (!nextTab || nextTab === activeOverviewAuditTab) return;
        const target = auditTabs.find((tab) => tab.id === nextTab);
        if (!target) return;
        activeOverviewAuditTab = nextTab;
        const wrapper = document.createElement("div");
        wrapper.innerHTML = buildAuditHubHtml();
        const nextHub = wrapper.firstElementChild;
        if (nextHub) {
          hubEl.replaceWith(nextHub);
          bindAuditHubEvents();
        }
      });
    });
  };

  if (!hasScanAnalytics) {
    container.innerHTML = `
      <div class="overview-dashboard-container">
        ${sourceSwitcherHtml}
        ${buildAuditHubHtml()}
        <div class="empty-state">
          <h3>${source === "library" ? "No Library Archive Indexed Yet" : "No Scan Analytics Yet"}</h3>
          <p>${source === "library" ? "Add &amp; sync folders in Library Mode to inspect full archive storage, file types, and health." : "Run a duplicate scan to inspect wasted space by folder and file type."}</p>
        </div>
      </div>
    `;
    bindSourceSwitcher();
    bindAuditHubEvents();
    return;
  }

  const maxFolderBytes = folderEntries.length ? folderEntries[0][1] : 1;
  const totalTypeBytes = typeEntries.reduce((acc, [, v]) => acc + v, 0) || 1;
  const topType = typeEntries.length ? typeEntries[0][0] : "—";

  const clonedCardHtml = clonedFolders.length
    ? `
      <section class="dash-card gear-card cloned-folders-card">
        <div class="gear-card-header">
          <div class="gear-card-title-group">
            <h3 data-help-title="Cloned Folders" data-help-body="Spots entire folders that are full copies of another folder so you can clean up redundant folder backups in one step.">Cloned Folders</h3>
            <span class="set-card-subtitle">Redundant folder copies detected in scan</span>
          </div>
          <span class="gear-card-badge">${clonedFolders.length} folder${clonedFolders.length === 1 ? "" : "s"}</span>
        </div>
        <div class="cloned-list overview-audit-scroll-list">
          ${clonedFolders
            .map((item, idx) => {
              const dupCount = Number(item.duplicate_count ?? item.redundant_paths?.length ?? 0);
              const overlap = Math.round(Number(item.overlap_pct ?? 0));
              const wasted = Number(item.wasted_bytes ?? 0);
              const pathsCount = Array.isArray(item.redundant_paths) ? item.redundant_paths.length : 0;
              return `
                <div class="cloned-row">
                  <div class="cloned-row-main">
                    <div class="cloned-paths-line">
                      <span class="cloned-folder-name is-redundant" title="${escapeHtml(item.redundant_folder)}">${escapeHtml(shortFolderLabel(item.redundant_folder))}</span>
                      <span class="cloned-arrow" aria-hidden="true">&rarr;</span>
                      <span class="cloned-folder-name is-reference" title="${escapeHtml(item.reference_folder)}">${escapeHtml(shortFolderLabel(item.reference_folder))}</span>
                    </div>
                    <div class="cloned-meta-line">
                      <span class="pill pill-warn">${dupCount.toLocaleString()} dupes</span>
                      <span class="pill pill-sim">${overlap}% overlap</span>
                      <span class="pill pill-meta">${escapeHtml(formatBytes(wasted))}</span>
                    </div>
                  </div>
                  <button type="button" class="btn btn-primary btn-xs cloned-select-btn"
                          data-select-cloned="${idx}" ${pathsCount === 0 ? "disabled" : ""}
                          title="Select all ${pathsCount} redundant files from ${escapeHtml(item.redundant_folder)}">
                    Select Redundant
                  </button>
                </div>
              `;
            })
            .join("")}
        </div>
      </section>
    `
    : "";

  const folderBarsHtml = folderEntries.length
    ? folderEntries
        .map(([folder, bytes]) => {
          const pct = Math.max(3, Math.round((bytes / maxFolderBytes) * 100));
          const shortName = folder.split(/[/\\]/).filter(Boolean).pop() || folder;
          return `
            <div class="bar-item clickable" data-folder-filter="${escapeHtml(folder)}" title="Click to filter results by ${escapeHtml(folder)}">
              <div class="bar-header">
                <span class="bar-label">${escapeHtml(shortName)}</span>
                <span class="bar-value">${escapeHtml(formatBytes(bytes))}</span>
              </div>
              <div class="bar-track">
                <div class="bar-fill" style="width: ${pct}%"></div>
              </div>
            </div>
          `;
        })
        .join("")
    : `<div class="folder-empty">No folder breakdown available.</div>`;

  const typeBarsHtml = typeEntries.length
    ? typeEntries
        .map(([ext, bytes]) => {
          const share = ((bytes / totalTypeBytes) * 100).toFixed(1);
          const width = Math.max(3, Math.round((bytes / totalTypeBytes) * 100));
          const displayExt = ext || ".none";
          return `
            <div class="bar-item clickable" data-type-filter="${escapeHtml(ext || "")}" title="Click to filter results by ${escapeHtml(displayExt)}">
              <div class="bar-header">
                <span class="bar-label">${escapeHtml(displayExt)}</span>
                <span class="bar-value">${escapeHtml(formatBytes(bytes))} (${share}%)</span>
              </div>
              <div class="bar-track">
                <div class="bar-fill green" style="width: ${width}%"></div>
              </div>
            </div>
          `;
        })
        .join("")
    : `<div class="folder-empty">No file type breakdown available.</div>`;

  const kpiGridHtml =
    source === "library"
      ? (() => {
          const totalItems = Number(libSummary.total_items || 0);
          const photos = Number(libSummary.total_photos || 0);
          const videos = Number(libSummary.total_videos || 0);
          const audio = Number(libSummary.total_audio || 0);
          const totalBytes = Number(libSummary.total_bytes || 0);
          const onlineRoots = Number(libSummary.online_roots || 0);
          const offlineRoots = Number(libSummary.offline_roots || 0);
          const reclaimBytes = Number(libSummary.blurry_bytes || 0) + Number(libSummary.clutter_bytes || 0);
          const reclaimCount = Number(libSummary.blurry_count || 0) + Number(libSummary.clutter_count || 0);
          const ratedCount = Number(libSummary.rated_count || 0);
          return `
            <div class="kpi-grid gear-kpi-grid">
              <div class="kpi-card gear-kpi-card is-accent-blue">
                <div class="kpi-label">Indexed Media</div>
                <div class="kpi-value">${totalItems.toLocaleString()}</div>
                <div class="kpi-sub">${photos.toLocaleString()} photos &middot; ${videos.toLocaleString()} videos${audio > 0 ? ` &middot; ${audio.toLocaleString()} audio` : ""}</div>
              </div>
              <div class="kpi-card gear-kpi-card is-accent-green">
                <div class="kpi-label">Total Archive Size</div>
                <div class="kpi-value accent">${escapeHtml(formatBytes(totalBytes))}</div>
                <div class="kpi-sub">${onlineRoots} online${offlineRoots > 0 ? ` &middot; ${offlineRoots} offline` : ""} folder${onlineRoots + offlineRoots === 1 ? "" : "s"}</div>
              </div>
              <div class="kpi-card gear-kpi-card ${reclaimCount > 0 ? "is-accent-amber" : "is-accent-green"}">
                <div class="kpi-label">Blurry / Clutter Reclaimable</div>
                <div class="kpi-value ${reclaimCount > 0 ? "is-warn" : ""}">${escapeHtml(formatBytes(reclaimBytes))}</div>
                <div class="kpi-sub">${reclaimCount.toLocaleString()} flagged item${reclaimCount === 1 ? "" : "s"}</div>
              </div>
              <div class="kpi-card gear-kpi-card ${healthIssues.length > 0 ? "is-accent-red" : "is-accent-purple"}">
                <div class="kpi-label">Rated Photos</div>
                <div class="kpi-value">${ratedCount.toLocaleString()}</div>
                <div class="kpi-sub">${Number(libSummary.blink_count || 0).toLocaleString()} blinks detected</div>
              </div>
            </div>
          `;
        })()
      : `
        <div class="kpi-grid gear-kpi-grid">
          <div class="kpi-card gear-kpi-card is-accent-blue">
            <div class="kpi-label">Duplicate Sets</div>
            <div class="kpi-value">${summary.totalSets.toLocaleString()}</div>
          </div>
          <div class="kpi-card gear-kpi-card is-accent-green">
            <div class="kpi-label">Reclaimable Space</div>
            <div class="kpi-value accent">${escapeHtml(formatBytes(summary.totalWastedSpace))}</div>
          </div>
          <div class="kpi-card gear-kpi-card is-accent-amber">
            <div class="kpi-label">Selected Files</div>
            <div class="kpi-value">${summary.selectedCount.toLocaleString()}</div>
          </div>
          <div class="kpi-card gear-kpi-card ${healthIssues.length > 0 ? "is-accent-red" : "is-accent-purple"}">
            <div class="kpi-label">Top File Type</div>
            <div class="kpi-value">${escapeHtml(topType)}</div>
          </div>
        </div>
      `;

  const folderChartTitle = source === "library" ? "Archive Space by Folder" : "Wasted Space by Folder";
  const typeChartTitle = source === "library" ? "Archive Space by File Type" : "Wasted Space by File Type";

  container.innerHTML = `
    <div class="overview-dashboard-container">
      ${sourceSwitcherHtml}

      ${kpiGridHtml}

      ${buildAuditHubHtml()}

      <div class="gear-two-col-grid">
        <section class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3>${folderChartTitle}</h3>
              <span class="set-card-subtitle">(click to filter)</span>
            </div>
            <span class="gear-card-badge">${folderEntries.length} folder${folderEntries.length === 1 ? "" : "s"}</span>
          </div>
          <div class="bar-list">${folderBarsHtml}</div>
        </section>
        <section class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3>${typeChartTitle}</h3>
              <span class="set-card-subtitle">(click to filter)</span>
            </div>
            <span class="gear-card-badge">${typeEntries.length} type${typeEntries.length === 1 ? "" : "s"}</span>
          </div>
          <div class="bar-list">${typeBarsHtml}</div>
        </section>
      </div>

      ${clonedCardHtml}
    </div>
  `;

  bindSourceSwitcher();
  bindAuditHubEvents();

  container.querySelectorAll("[data-select-cloned]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.selectCloned);
      const entry = clonedFolders[idx];
      if (entry) onSelectClonedFolder?.(entry);
    });
  });

  container.querySelectorAll("[data-folder-filter]").forEach((el) => {
    el.addEventListener("click", () => {
      const folderPath = el.dataset.folderFilter;
      if (source === "library" && typeof overviewOptions?.onLibraryFolderClick === "function") {
        const meta = folderMeta[folderPath] || {};
        overviewOptions.onLibraryFolderClick(meta.root_id ?? null, folderPath);
      } else {
        onFolderClick?.(folderPath);
      }
    });
  });

  container.querySelectorAll("[data-type-filter]").forEach((el) => {
    el.addEventListener("click", () => {
      const val = el.dataset.typeFilter;
      if (!val) return;
      if (source === "library" && typeof overviewOptions?.onLibraryTypeClick === "function") {
        overviewOptions.onLibraryTypeClick(val);
      } else {
        (onTypeClick || onFolderClick)?.(val);
      }
    });
  });
}

function buildSvgBarChartHtml(buckets, options = {}) {
  const list = Array.isArray(buckets) ? buckets : [];
  const valueKey = options.valueKey || "count";
  const formatVal = options.formatVal || ((v) => Number(v || 0).toLocaleString());
  const barClass = options.barClass || "gear-svg-bar";
  const emptyText = options.emptyText || "No EXIF data in current scan.";

  const values = list.map((b) => Number(b?.[valueKey] || 0));
  const maxVal = Math.max(0, ...values);
  if (!list.length || maxVal <= 0) {
    return `<div class="gear-chart-empty">${escapeHtml(emptyText)}</div>`;
  }

  const width = 420;
  const height = 136;
  const padTop = 20;
  const padBottom = 26;
  const padX = 10;
  const plotH = height - padTop - padBottom;
  const n = list.length;
  const slotW = (width - padX * 2) / n;
  const barW = Math.max(12, Math.min(44, slotW * 0.62));

  const barsSvg = list
    .map((b, i) => {
      const val = Number(b?.[valueKey] || 0);
      const label = String(b?.label ?? "");
      const h = val > 0 ? Math.max(3, Math.round((val / maxVal) * plotH)) : 0;
      const x = padX + i * slotW + (slotW - barW) / 2;
      const y = padTop + (plotH - h);
      const cx = padX + i * slotW + slotW / 2;
      const tipExtra =
        valueKey === "bytes" && typeof b?.count === "number"
          ? ` (${b.count.toLocaleString()} files)`
          : "";
      const valLabel = val > 0 ? formatVal(val) : "";
      return `
        <g class="gear-svg-col">
          <title>${escapeHtml(label)}: ${escapeHtml(formatVal(val))}${escapeHtml(tipExtra)}</title>
          <rect class="${barClass}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h}" rx="3" />
          ${valLabel ? `<text class="gear-svg-val" x="${cx.toFixed(1)}" y="${Math.max(11, y - 5).toFixed(1)}" text-anchor="middle">${escapeHtml(valLabel)}</text>` : ""}
          <text class="gear-svg-lbl" x="${cx.toFixed(1)}" y="${(height - 8).toFixed(1)}" text-anchor="middle">${escapeHtml(label)}</text>
        </g>
      `;
    })
    .join("");

  return `
    <svg class="gear-svg-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(options.ariaLabel || "Bar chart")}">
      <line class="gear-svg-axis" x1="${padX}" y1="${padTop + plotH}" x2="${width - padX}" y2="${padTop + plotH}" />
      ${barsSvg}
    </svg>
  `;
}

function buildSweetSpotSvgHtml(lensProfile) {
  const buckets = Array.isArray(lensProfile?.buckets) ? lensProfile.buckets : [];
  const populated = buckets.filter((b) => Number(b?.count || 0) > 0);
  if (!populated.length) {
    return `<div class="gear-chart-empty">Not enough aperture data yet.</div>`;
  }
  const width = 440;
  const height = 148;
  const padTop = 24;
  const padBottom = 30;
  const padX = 14;
  const plotH = height - padTop - padBottom;
  const n = buckets.length;
  const slotW = (width - padX * 2) / n;
  const barW = Math.max(14, Math.min(36, slotW * 0.56));
  const maxSharp = Math.max(1, ...populated.map((b) => Number(b?.p75_sharpness || 0)));

  const pts = [];
  const barsSvg = buckets
    .map((b, i) => {
      const cnt = Number(b?.count || 0);
      const val = Number(b?.p75_sharpness || 0);
      const med = Number(b?.median_sharpness || 0);
      const isSweet = Boolean(b?.is_sweet_spot);
      const cx = padX + i * slotW + slotW / 2;
      const x = cx - barW / 2;
      const h = cnt > 0 && val > 0 ? Math.max(6, Math.round((val / maxSharp) * plotH)) : 0;
      const y = padTop + (plotH - h);
      if (cnt > 0 && val > 0) {
        pts.push(`${cx.toFixed(1)},${y.toFixed(1)}`);
      }
      const cls = isSweet ? "gear-svg-bar is-green" : "gear-svg-bar is-teal";
      const tip =
        cnt > 0
          ? `${b.label}: P75 sharpness ${Math.round(val)} (median ${Math.round(med)}, ${Number(b.sharp_rate_pct || 0).toFixed(0)}% sharp, n=${cnt})${isSweet ? " ★ SWEET SPOT" : ""}`
          : `${b.label}: 0 shots`;
      return `
        <g class="gear-svg-col">
          <title>${escapeHtml(tip)}</title>
          ${h > 0 ? `<rect class="${cls}" x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${barW.toFixed(1)}" height="${h}" rx="3" />` : `<rect class="optlab-empty-bar" x="${x.toFixed(1)}" y="${(padTop + plotH - 3).toFixed(1)}" width="${barW.toFixed(1)}" height="3" rx="1.5" />`}
          ${h > 0 ? `<text class="gear-svg-val ${isSweet ? "is-sweet" : ""}" x="${cx.toFixed(1)}" y="${Math.max(12, y - 6).toFixed(1)}" text-anchor="middle">${isSweet ? "★ " : ""}${Math.round(val)}</text>` : ""}
          <text class="gear-svg-lbl" x="${cx.toFixed(1)}" y="${(height - 14).toFixed(1)}" text-anchor="middle">${escapeHtml(b.label)}</text>
          ${cnt > 0 ? `<text class="optlab-count-lbl" x="${cx.toFixed(1)}" y="${(height - 3).toFixed(1)}" text-anchor="middle">n=${cnt}</text>` : ""}
        </g>
      `;
    })
    .join("");

  const polylineSvg =
    pts.length >= 2
      ? `<polyline class="optlab-curve-line" fill="none" points="${pts.join(" ")}" />`
      : "";

  return `
    <svg class="gear-svg-chart optlab-svg-chart" viewBox="0 0 ${width} ${height}" role="img" aria-label="Aperture sharpness sweet-spot curve for ${escapeHtml(lensProfile.lens || "lens")}">
      <line class="gear-svg-axis" x1="${padX}" y1="${padTop + plotH}" x2="${width - padX}" y2="${padTop + plotH}" />
      ${barsSvg}
      ${polylineSvg}
    </svg>
  `;
}

function buildOpticalLabSectionHtml(opticalLab, options = {}) {
  const lab = opticalLab || {};
  const sweetSpots = Array.isArray(lab.lens_sweet_spots) ? lab.lens_sweet_spots : [];
  const handheld = Array.isArray(lab.handheld_limits) ? lab.handheld_limits : [];
  const blurDiag = lab.blur_diagnosis || {};
  const labSummary = lab.summary || {};

  const selectedLensIdx = Math.max(
    0,
    Math.min(sweetSpots.length - 1, Number(options.selectedSweetSpotIdx || 0))
  );
  const activeLens = sweetSpots[selectedLensIdx] || null;

  const sweetSpotBody = activeLens
    ? `
      ${
        sweetSpots.length > 1
          ? `
        <div class="optlab-lens-pills" role="tablist" aria-label="Select lens curve">
          ${sweetSpots
            .slice(0, 8)
            .map(
              (lp, idx) => `
            <button type="button" class="optlab-lens-pill ${idx === selectedLensIdx ? "active" : ""}" data-optlab-lens-idx="${idx}" title="${escapeHtml(lp.lens)} (${lp.total_shots} shots)">
              ${escapeHtml(lp.lens.length > 28 ? `${lp.lens.slice(0, 26)}…` : lp.lens)}
              <span class="optlab-pill-badge">${escapeHtml(lp.best_bucket || "")}</span>
            </button>
          `
            )
            .join("")}
        </div>
      `
          : ""
      }
      <div class="optlab-insight-banner is-good">
        <strong>${escapeHtml(activeLens.lens)}:</strong> ${escapeHtml(activeLens.insight || "")}
      </div>
      ${buildSweetSpotSvgHtml(activeLens)}
      <div class="optlab-footnote">
        Bokeh-fair P75 sharpness per f-stop (reduces shallow-DoF portrait bias when comparing wide-open vs. stopped-down).
      </div>
    `
    : `<div class="gear-chart-empty">Need named lens + aperture EXIF + sharpness data (at least ${Number(labSummary.min_bucket_samples || 3)} shots per f-stop) to plot your lens sweet-spot curve.</div>`;

  const handheldBody = handheld.length
    ? `
      <div class="optlab-handheld-list">
        ${handheld
          .map((row) => {
            const hasCliff = Boolean(row.cliff_bucket);
            const activeBuckets = (Array.isArray(row.buckets) ? row.buckets : []).filter(
              (b) => Number(b.count || 0) > 0
            );
            const stripHtml = activeBuckets
              .map((b) => {
                const pct = Math.max(0, Math.min(100, Math.round(Number(b.sharp_rate_pct || 0))));
                const cls = b.is_cliff
                  ? "is-cliff"
                  : b.is_safe_limit
                    ? "is-safe"
                    : pct >= 75
                      ? "is-good"
                      : pct >= 50
                        ? "is-mid"
                        : "is-bad";
                return `
                  <div class="optlab-sh-cell ${cls}" title="${escapeHtml(row.focal_bucket)} @ ${escapeHtml(b.label)}: ${pct}% sharp (${b.count} shots, median sharpness ${Math.round(Number(b.median_sharpness || 0))})">
                    <span class="optlab-sh-stop">${escapeHtml(b.label)}</span>
                    <span class="optlab-sh-pct">${pct}%</span>
                    <span class="optlab-sh-n">n=${Number(b.count || 0)}</span>
                  </div>
                `;
              })
              .join("");
            return `
              <div class="optlab-hh-row">
                <div class="optlab-hh-head">
                  <span class="pill pill-sim">${escapeHtml(row.focal_bucket)}</span>
                  <span class="optlab-hh-insight ${hasCliff ? "is-warn" : "is-good"}">${escapeHtml(row.insight || "")}</span>
                </div>
                <div class="optlab-sh-strip">${stripHtml}</div>
              </div>
            `;
          })
          .join("")}
      </div>
      <div class="optlab-footnote">
        ${Number(labSummary.shutter_exif_count || 0).toLocaleString()} photo(s) with shutter EXIF analyzed${Number(labSummary.tripod_excluded_count || 0) > 0 ? ` &middot; ${Number(labSummary.tripod_excluded_count).toLocaleString()} tripod/long-exposure shot(s) (≥0.8s) excluded automatically` : ""}.
      </div>
    `
    : `<div class="gear-chart-empty">No hand-held shutter speed + focal length data yet. Run a scan or click <strong>Refresh</strong> to hydrate shutter EXIF headers.</div>`;

  const totalBlurry = Number(blurDiag.total_blurry || 0);
  const classifiedCnt = Number(blurDiag.classified_count || 0);
  const motionCnt = Number(blurDiag.motion_blur_count || 0);
  const defocusCnt = Number(blurDiag.defocus_count || 0);
  const motionPct = Number(blurDiag.motion_blur_pct || 0);
  const defocusPct = Number(blurDiag.defocus_pct || 0);
  const byLens = Array.isArray(blurDiag.by_lens) ? blurDiag.by_lens : [];
  const samples = Array.isArray(blurDiag.samples) ? blurDiag.samples : [];
  const diagnosing = Boolean(options.diagnosingBlur);

  const blurDiagBody =
    totalBlurry === 0
      ? `<div class="health-ok-banner" role="status"><span class="health-ok-dot" aria-hidden="true"></span><span>No soft/blurry photos detected in this dataset.</span></div>`
      : `
        <div class="optlab-blur-head">
          <div class="optlab-blur-pills">
            <span class="pill pill-meta">Blurry Total: <strong>${totalBlurry.toLocaleString()}</strong></span>
            <span class="pill pill-meta">FFT Classified: <strong>${classifiedCnt.toLocaleString()}</strong></span>
            <span class="pill ${motionCnt > 0 ? "pill-warn" : "pill-meta"}">Camera Shake / Motion: <strong>${motionCnt.toLocaleString()}</strong>${classifiedCnt ? ` (${motionPct.toFixed(0)}%)` : ""}</span>
            <span class="pill ${defocusCnt > 0 ? "pill-sim" : "pill-meta"}">Missed Focus / Defocus: <strong>${defocusCnt.toLocaleString()}</strong>${classifiedCnt ? ` (${defocusPct.toFixed(0)}%)` : ""}</span>
          </div>
          <button type="button" class="btn btn-primary btn-xs" id="btn-optlab-diagnose-blur" ${diagnosing ? "disabled" : ""} title="Run pure-NumPy 2D-FFT directional spectrum analysis on blurry photos (cached in HashCache)">
            ${diagnosing ? "Analyzing FFT…" : classifiedCnt < totalBlurry ? "Analyze Blur Types (FFT)" : "Re-check Blur (FFT)"}
          </button>
        </div>
        ${
          classifiedCnt > 0
            ? `
          <div class="optlab-split-bar" role="img" aria-label="Motion blur ${motionPct.toFixed(0)}% vs Defocus ${defocusPct.toFixed(0)}%">
            <div class="optlab-split-motion" style="width: ${Math.max(0, Math.min(100, motionPct))}%">${motionPct >= 14 ? `Motion ${motionPct.toFixed(0)}%` : ""}</div>
            <div class="optlab-split-defocus" style="width: ${Math.max(0, Math.min(100, defocusPct))}%">${defocusPct >= 14 ? `Defocus ${defocusPct.toFixed(0)}%` : ""}</div>
          </div>
        `
            : `<div class="optlab-footnote">Click <strong>Analyze Blur Types (FFT)</strong> to separate directional camera shake from isotropic missed focus using 2D frequency anisotropy (~4 ms per blurry photo, cached permanently).</div>`
        }
        ${
          byLens.length > 0
            ? `
          <div class="gear-table-wrap" style="margin-top: 10px;">
            <table class="gear-table">
              <thead>
                <tr>
                  <th>Lens</th>
                  <th class="gear-th-num">Motion Shake</th>
                  <th class="gear-th-num">Defocus</th>
                  <th>Primary Cause</th>
                </tr>
              </thead>
              <tbody>
                ${byLens
                  .map((r) => {
                    const causeLabel =
                      r.dominant_cause === "motion_blur"
                        ? "Camera Shake (use faster shutter)"
                        : r.dominant_cause === "defocus"
                          ? "Missed Focus / AF"
                          : "Mixed";
                    return `
                      <tr>
                        <td class="gear-td-name" title="${escapeHtml(r.lens)}">${escapeHtml(r.lens)}</td>
                        <td class="gear-td-num ${r.motion_blur > r.defocus ? "is-warn" : ""}">${Number(r.motion_blur || 0)}</td>
                        <td class="gear-td-num">${Number(r.defocus || 0)}</td>
                        <td><span class="pill ${r.dominant_cause === "motion_blur" ? "pill-warn" : "pill-sim"}">${escapeHtml(causeLabel)}</span></td>
                      </tr>
                    `;
                  })
                  .join("")}
              </tbody>
            </table>
          </div>
        `
            : ""
        }
        ${
          samples.length > 0
            ? `
          <div class="optlab-samples-list">
            ${samples
              .slice(0, 8)
              .map(
                (sm, idx) => `
              <button type="button" class="optlab-sample-chip ${sm.blur_type === "motion_blur" ? "is-motion" : "is-defocus"}" data-optlab-sample-idx="${idx}" title="${escapeHtml(sm.path)} — click to open">
                <span class="optlab-sample-tag">${sm.blur_type === "motion_blur" ? `Shake${sm.angle_deg != null ? ` ${Math.round(sm.angle_deg)}°` : ""}` : "Defocus"}</span>
                <span class="optlab-sample-name">${escapeHtml(sm.name)}</span>
                ${sm.shutter ? `<span class="optlab-sample-meta">${escapeHtml(sm.shutter)}</span>` : ""}
                ${sm.fnumber ? `<span class="optlab-sample-meta">f/${escapeHtml(String(sm.fnumber))}</span>` : ""}
              </button>
            `
              )
              .join("")}
          </div>
        `
            : ""
        }
      `;

  return {
    samples,
    html: `
      <div class="optlab-section">
        <div class="optlab-section-header">
          <div>
            <h3 data-help-title="Optical Lab" data-help-body="Learns from your own photos to show which aperture makes each lens sharpest, how slow you can shoot hand-held without blur, and whether blurry photos were camera shake or missed focus.">Optical Lab <span class="set-card-subtitle">(Real-World Lens Sweet-Spots &middot; Hand-Held Shutter Limits &middot; FFT Blur Diagnosis)</span></h3>
          </div>
        </div>
        <div class="gear-charts-grid">
          <div class="chart-card">
            <h3>Aperture Sweet-Spot Curve <span class="set-card-subtitle">(per lens)</span></h3>
            ${sweetSpotBody}
          </div>
          <div class="chart-card">
            <h3>Personal Hand-Held Shutter Limit <span class="set-card-subtitle">(sharp % by focal range)</span></h3>
            ${handheldBody}
          </div>
        </div>
        <div class="chart-card">
          <h3>Motion Blur vs. Missed Focus Diagnosis <span class="set-card-subtitle">(2D-FFT Directional Anisotropy)</span></h3>
          ${blurDiagBody}
        </div>
        ${renderOpticalLabV2Html(options?.opticalLabV2, options?.selectedV2LensIdx || 0)}
      </div>
    `,
  };
}

function renderOpticalLabV2Html(v2, selectedIdx = 0) {
  if (!v2 || typeof v2 !== "object") return "";
  const curves = Array.isArray(v2.lens_curves) ? v2.lens_curves : [];
  const hm = v2.af_heatmap || {};
  const fa = v2.focal_advisor || {};
  if (!curves.length && !fa.total_with_focal && !hm.matched_photos) return "";

  const safeIdx = Math.max(0, Math.min(selectedIdx, Math.max(0, curves.length - 1)));
  const activeLens = curves[safeIdx] || null;

  // 1. Sharpness vs Aperture SVG Curve
  let curveHtml = `<p class="empty-inline">Not enough multi-aperture sharpness samples yet.</p>`;
  if (activeLens && Array.isArray(activeLens.curve) && activeLens.curve.length) {
    const pts = activeLens.curve;
    const maxS = Math.max(1, ...pts.map((p) => Number(p.trimmed_mean_sharpness || 0)));
    const minS = Math.min(...pts.map((p) => Number(p.trimmed_mean_sharpness || 0)));
    const span = Math.max(10, maxS - minS * 0.85);
    const W = 420;
    const H = 150;
    const padX = 28;
    const padY = 20;
    const coords = pts.map((p, i) => {
      const x = pts.length === 1 ? W / 2 : padX + (i / (pts.length - 1)) * (W - padX * 2);
      const normY = (Number(p.trimmed_mean_sharpness || 0) - minS * 0.85) / span;
      const y = H - padY - Math.max(0, Math.min(1, normY)) * (H - padY * 2);
      return { x: Number(x.toFixed(1)), y: Number(y.toFixed(1)), p };
    });
    const polyPts = coords.map((c) => `${c.x},${c.y}`).join(" ");
    const dotsHtml = coords
      .map((c) => {
        const isSweet = c.p.aperture === activeLens.sweet_spot_aperture;
        return `
          <circle cx="${c.x}" cy="${c.y}" r="${isSweet ? 5.5 : 3.8}" class="optlab-v2-dot ${isSweet ? "is-sweet" : ""}" data-optlab-filter-lens="${escapeHtml(activeLens.lens)}" data-optlab-filter-aperture="${escapeHtml(c.p.label)}" style="cursor:pointer;">
            <title>${escapeHtml(c.p.label)}: Trimmed Mean S:${c.p.trimmed_mean_sharpness} · Median S:${c.p.median_sharpness} · ${c.p.sample_count} shots · Keepers ${c.p.keeper_rate_pct}% (Click to view in Library)</title>
          </circle>
          <text x="${c.x}" y="${H - 4}" text-anchor="middle" class="optlab-v2-axis">${escapeHtml(c.p.label)}</text>
        `;
      })
      .join("");
    const optionsHtml = curves
      .map((c, idx) => `<option value="${idx}" ${idx === safeIdx ? "selected" : ""}>${escapeHtml(c.lens)} (${c.total_samples} shots · Sweet: ${escapeHtml(c.sweet_spot_label)})</option>`)
      .join("");
    curveHtml = `
      <div class="optlab-v2-toolbar">
        <select class="input-select select-compact" id="optlab-v2-lens-select" aria-label="Select Lens" title="Choose a lens to inspect its outlier-trimmed sharpness vs. aperture curve">${optionsHtml}</select>
        <button type="button" class="pill pill-best" id="btn-optlab-v2-filter-sweet" data-optlab-filter-lens="${escapeHtml(activeLens.lens)}" title="Filter Library to shots taken with ${escapeHtml(activeLens.lens)} (Sweet Spot ${escapeHtml(activeLens.sweet_spot_label)})" style="cursor:pointer;border:none;">Sweet Spot: ${escapeHtml(activeLens.sweet_spot_label)} &middot; S:${activeLens.peak_sharpness}</button>
      </div>
      <svg viewBox="0 0 ${W} ${H}" class="optlab-v2-svg" role="img" aria-label="Lens Sharpness vs Aperture Curve">
        <polyline fill="none" stroke="var(--accent)" stroke-width="2.5" points="${polyPts}" />
        ${dotsHtml}
      </svg>
      <div class="set-card-subtitle">${escapeHtml(activeLens.advice || "")}</div>
    `;
  }

  // 2. 3x3 AF Hit-Rate Heatmap
  const zones = Array.isArray(hm.zones) ? hm.zones : [];
  const hmCells = zones
    .map((z) => {
      const pct = z.hit_rate_pct;
      const cls = pct === null || pct === undefined ? "is-empty" : pct >= 80 ? "is-high" : pct >= 55 ? "is-mid" : "is-low";
      const pctLabel = pct === null || pct === undefined ? "—" : `${pct}%`;
      return `
        <div class="optlab-v2-hm-cell ${cls}" title="${escapeHtml(z.label)}: ${pctLabel} (${z.hits}/${z.total} sharp)">
          <span class="optlab-v2-hm-zone">${escapeHtml(z.label)}</span>
          <strong class="optlab-v2-hm-val">${pctLabel}</strong>
          <span class="optlab-v2-hm-sub">${z.total} shots</span>
        </div>
      `;
    })
    .join("");
  const afSummary = hm.matched_photos > 0
    ? `Center: <strong>${hm.center_hit_rate_pct ?? "—"}%</strong> &middot; Mid: <strong>${hm.mid_hit_rate_pct ?? "—"}%</strong> &middot; Edge: <strong>${hm.edge_hit_rate_pct ?? "—"}%</strong> (${hm.matched_photos} AF shots)`
    : `No AF-point headers sampled yet — click <strong>Re-sample AF (80)</strong> to scan EXIF autofocus points.`;

  // 3. Focal-Length Usage Advisor
  const buckets = Array.isArray(fa.buckets) ? fa.buckets : [];
  const maxPct = Math.max(1, ...buckets.map((b) => Number(b.share_pct || 0)));
  const focalBars = buckets
    .map((b) => {
      const w = Math.round((Number(b.share_pct || 0) / maxPct) * 100);
      return `
        <div class="optlab-v2-focal-row">
          <span class="optlab-v2-focal-lbl">${escapeHtml(b.label)}</span>
          <div class="optlab-v2-focal-track"><div class="optlab-v2-focal-fill" style="width:${w}%"></div></div>
          <span class="optlab-v2-focal-meta">${b.share_pct}% (${b.count}) &middot; ★${b.keeper_rate_pct}%</span>
        </div>
      `;
    })
    .join("");

  return `
    <div class="optlab-v2-panel" id="optlab-v2-panel">
      <div class="optlab-v2-header">
        <h3>Optical Lab 2.0 <span class="set-card-subtitle">(Trimmed Sharpness Curve &middot; 3&times;3 AF Hit-Rate Heatmap &middot; Focal-Length Advisor &middot; ${v2.total_photos_analyzed || 0} photos in ${v2.elapsed_ms || 0} ms)</span></h3>
      </div>
      <div class="gear-charts-grid">
        <div class="chart-card">
          <h3>Sharpness vs. Aperture Curve <span class="set-card-subtitle">(Outlier-Trimmed)</span></h3>
          ${curveHtml}
        </div>
        <div class="chart-card">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <h3>3&times;3 AF Hit-Rate Heatmap <span class="set-card-subtitle">(Center vs. Edge)</span></h3>
            <button type="button" class="btn btn-xs btn-secondary" id="btn-optlab-v2-sample-af" title="Sample EXIF autofocus point headers from up to 80 photos to build or refresh the 3×3 AF heatmap">Re-sample AF (80)</button>
          </div>
          <div class="optlab-v2-hm-grid">${hmCells}</div>
          <div class="set-card-subtitle optlab-v2-hm-foot">${afSummary}</div>
        </div>
      </div>
      <div class="chart-card">
        <h3>Focal-Length Usage Advisor <span class="set-card-subtitle">(${escapeHtml(fa.advice || "")})</span></h3>
        <div class="optlab-v2-focal-list">${focalBars}</div>
      </div>
    </div>
  `;
}

function gearRatePillHtml(pctVal, kind = "blurry") {
  const num = Number(pctVal || 0);
  const label = `${num.toFixed(1)}%`;
  let cls = "is-neutral";
  if (kind === "keeper") {
    if (num >= 40) cls = "is-good";
    else if (num >= 15) cls = "is-warn";
    else cls = "is-neutral";
  } else if (kind === "blink") {
    if (num >= 20) cls = "is-bad";
    else if (num >= 8) cls = "is-warn";
    else if (num > 0) cls = "is-good";
    else cls = "is-neutral";
  } else {
    // blurry
    if (num >= 25) cls = "is-bad";
    else if (num >= 10) cls = "is-warn";
    else if (num > 0) cls = "is-good";
    else cls = "is-neutral";
  }
  return `<span class="gear-pill ${cls}">${escapeHtml(label)}</span>`;
}

function gearMiniBarHtml(valueLabel, pct, fillClass = "") {
  const clamped = Math.max(0, Math.min(100, Math.round(Number(pct || 0))));
  const fillCls = fillClass ? `gear-mini-fill ${fillClass}` : "gear-mini-fill";
  return `
    <span class="gear-bar-cell">
      <span class="gear-bar-val">${escapeHtml(valueLabel)}</span>
      <span class="gear-mini-track" aria-hidden="true">
        <span class="${fillCls}" style="width: ${clamped}%"></span>
      </span>
    </span>
  `;
}

export function renderGearAnalytics(
  container,
  data,
  sortState = { key: "photo_count", dir: "desc" },
  onGearFilter = null,
  onPersonFilter = null,
  opticalLabOptions = {}
) {
  if (!container) return;
  const activeSource = data?.source === "library" || opticalLabOptions?.source === "library" ? "library" : "session";
  const libraryAvailable = Boolean(data?.library_available || activeSource === "library");
  const s = data?.summary || {};
  const hasSummaryMeta = Boolean(data?.has_data && s && Number(s.total_files || 0) > 0);
  const wastePctStr = Number(s.waste_pct || 0) > 0 ? ` · ${Number(s.waste_pct).toFixed(1)}% dup` : "";
  const sourceMetaHtml = hasSummaryMeta
    ? `
      <div class="gear-source-meta">
        <span class="gear-meta-pill" title="${Number(s.exif_files || 0).toLocaleString()} files with EXIF metadata"><strong>${Number(s.total_files || 0).toLocaleString()}</strong> files</span>
        <span class="gear-meta-pill" title="Duplicate waste: ${escapeHtml(formatBytes(s.duplicate_waste_bytes || 0))}"><strong>${escapeHtml(formatBytes(s.total_bytes || 0))}</strong>${escapeHtml(wastePctStr)}</span>
        <span class="gear-meta-pill"><strong>${Number(s.unique_lenses || 0).toLocaleString()}</strong> lenses</span>
        <span class="gear-meta-pill"><strong>${Number(s.unique_cameras || 0).toLocaleString()}</strong> cameras</span>
      </div>
    `
    : `<span class="set-card-subtitle">${activeSource === "library" ? "Analyzing persistent Library (library.db)" : "Analyzing active Session scan"}</span>`;

  const sourceSwitcherHtml = `
    <div class="optlab-source-bar">
      <div class="optlab-source-pills" role="tablist" aria-label="Analytics data source">
        <button type="button" class="btn btn-xs ${activeSource === "session" ? "btn-primary" : "btn-secondary"}" data-gear-source="session" title="Analyze gear and lens telemetry for the active Session scan">Current Scan</button>
        <button type="button" class="btn btn-xs ${activeSource === "library" ? "btn-primary" : "btn-secondary"}" data-gear-source="library" ${libraryAvailable ? "" : "disabled"} title="${libraryAvailable ? "Run Gear & Optical Lab across your entire persistent Library archive" : "Index folders in Library Mode first to enable archive-wide Optical Lab"}">Full Library Archive</button>
        <button type="button" class="btn btn-xs btn-secondary" data-gear-refresh="1" data-help-title="Refresh Statistics" data-help-body="Recalculates all Gear, Lens, People &amp; Optical Lab statistics fresh from your Library or Session.">&#8635; Refresh</button>
      </div>
      ${sourceMetaHtml}
    </div>
  `;

  const bindSourceSwitcher = () => {
    container.querySelectorAll("[data-gear-source]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextSrc = btn.dataset.gearSource;
        if (nextSrc && nextSrc !== activeSource) {
          opticalLabOptions?.onSourceChange?.(nextSrc);
        }
      });
    });
    container.querySelector("[data-gear-refresh]")?.addEventListener("click", () => {
      opticalLabOptions?.onRefresh?.();
    });
  };

  if (!data || !data.has_data || !data.summary || !data.summary.total_files) {
    container.innerHTML = `
      <div class="gear-dashboard-container">
        ${sourceSwitcherHtml}
        <div class="empty-state">
          <h3>No Gear &amp; Optical Lab Telemetry</h3>
          <p>${activeSource === "library" ? "Sync folders in Library Mode to analyze your entire archive." : "Run a scan first — or switch to Full Library Archive above to inspect your indexed archive."}</p>
        </div>
      </div>
    `;
    bindSourceSwitcher();
    return;
  }

  const hists = data.histograms || {};
  const storage = data.storage || {};
  const insights = data.insights || {};
  const rawLenses = Array.isArray(data.lenses) ? [...data.lenses] : [];
  const rawCameras = Array.isArray(data.cameras) ? [...data.cameras] : [];
  const topPeople = Array.isArray(insights.top_people) ? insights.top_people : [];
  const opticalLabView = buildOpticalLabSectionHtml(data.optical_lab, opticalLabOptions);

  const sortKey = sortState?.key || "photo_count";
  const sortDir = sortState?.dir === "asc" ? 1 : -1;
  const sortRows = (rows) =>
    rows.sort((a, b) => {
      const av = a?.[sortKey];
      const bv = b?.[sortKey];
      if (typeof av === "string" || typeof bv === "string") {
        return String(av || "").localeCompare(String(bv || "")) * sortDir;
      }
      return ((Number(av) || 0) - (Number(bv) || 0)) * sortDir;
    });

  sortRows(rawLenses);

  const arrow = (key) => (sortKey === key ? (sortDir === 1 ? " ▲" : " ▼") : "");
  const sortCls = (key) => (sortKey === key ? "gear-sort-btn is-sorted" : "gear-sort-btn");

  const maxLensShots = Math.max(1, ...rawLenses.map((r) => Number(r.photo_count || 0)));
  const maxLensSharp = Math.max(1, ...rawLenses.map((r) => Number(r.median_sharpness || 0)));
  const visibleCameras = rawCameras.slice(0, 12);
  const maxCamShots = Math.max(1, ...visibleCameras.map((r) => Number(r.photo_count || 0)));
  const maxPersonShots = Math.max(1, ...topPeople.map((p) => Number(p.photo_count || 0)));

  const lensRowsHtml = rawLenses.length
    ? rawLenses
        .map((r) => {
          const shots = Number(r.photo_count || 0);
          const shotSharePct = (shots / maxLensShots) * 100;
          const sharp = Number(r.median_sharpness || 0);
          const sharpPct = sharp > 0 ? (sharp / maxLensSharp) * 100 : 0;
          const keeperPct = Number(r.best_keeper_rate_pct || 0);
          return `
            <tr class="gear-row-clickable" data-gear-filter-kind="lens" data-gear-filter-value="${escapeHtml(r.name)}" title="Click to filter Results by lens: ${escapeHtml(r.name)}">
              <td class="gear-td-name" title="${escapeHtml(r.name)}">${escapeHtml(r.name)}</td>
              <td class="gear-td-num">${gearMiniBarHtml(shots.toLocaleString(), shotSharePct)}</td>
              <td class="gear-td-num">${sharp > 0 ? gearMiniBarHtml(String(Math.round(sharp)), sharpPct, "is-teal") : "—"}</td>
              <td class="gear-td-num">${gearRatePillHtml(r.blurry_rate_pct, "blurry")}</td>
              <td class="gear-td-num">${gearRatePillHtml(r.blink_rate_pct, "blink")}</td>
              <td class="gear-td-num">
                <span class="gear-bar-cell">
                  ${gearRatePillHtml(keeperPct, "keeper")}
                  <span class="gear-mini-track" aria-hidden="true">
                    <span class="gear-mini-fill is-green" style="width: ${Math.max(0, Math.min(100, Math.round(keeperPct)))}%"></span>
                  </span>
                </span>
              </td>
              <td class="gear-td-num">${escapeHtml(formatBytes(r.total_bytes || 0))}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="7" class="gear-chart-empty">No lens metadata available.</td></tr>`;

  const cameraRowsHtml = visibleCameras.length
    ? visibleCameras
        .map((r) => {
          const shots = Number(r.photo_count || 0);
          const shotSharePct = (shots / maxCamShots) * 100;
          return `
            <tr class="gear-row-clickable" data-gear-filter-kind="camera" data-gear-filter-value="${escapeHtml(r.name)}" title="Click to filter Results by camera: ${escapeHtml(r.name)}">
              <td class="gear-td-name" title="${escapeHtml(r.name)}">${escapeHtml(r.name)}</td>
              <td class="gear-td-num">${gearMiniBarHtml(shots.toLocaleString(), shotSharePct, "is-teal")}</td>
              <td class="gear-td-num">${r.median_sharpness > 0 ? Math.round(r.median_sharpness) : "—"}</td>
              <td class="gear-td-num">${gearRatePillHtml(r.blurry_rate_pct, "blurry")}</td>
              <td class="gear-td-num">${escapeHtml(formatBytes(r.total_bytes || 0))}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="5" class="gear-chart-empty">No camera metadata available.</td></tr>`;

  const peopleRowsHtml = topPeople.length
    ? topPeople
        .map((p) => {
          const cnt = Number(p.photo_count || 0);
          const sharePct = (cnt / maxPersonShots) * 100;
          return `
            <tr class="gear-row-clickable" data-people-filter-id="${escapeHtml(p.person_id)}" data-people-filter-name="${escapeHtml(p.name)}" title="Click to filter Results to ${escapeHtml(p.name)}">
              <td class="gear-td-name" title="${escapeHtml(p.name)}">${p.is_priority ? `<span class="gear-priority-star" aria-hidden="true">★</span>` : ""}${escapeHtml(p.name)}</td>
              <td class="gear-td-num">${gearMiniBarHtml(cnt.toLocaleString(), sharePct, "is-purple")}</td>
              <td class="gear-td-num">${Number(p.smile_rate_pct || 0).toFixed(1)}%</td>
              <td class="gear-td-num">${Number(p.eye_contact_rate_pct || 0).toFixed(1)}%</td>
              <td class="gear-td-num">${gearRatePillHtml(p.blink_rate_pct, "blink")}</td>
            </tr>
          `;
        })
        .join("")
    : `<tr><td colspan="5" class="gear-chart-empty">No named people indexed yet. Run People / Face clustering to populate portrait stats.</td></tr>`;

  const yearCount = Array.isArray(storage.by_year) ? storage.by_year.length : 0;
  const formatCount = Array.isArray(storage.by_format) ? storage.by_format.length : 0;

  container.innerHTML = `
    <div class="gear-dashboard-container">
      ${sourceSwitcherHtml}

      <div class="kpi-grid gear-kpi-grid">
        <div class="kpi-card gear-kpi-card is-accent-amber">
          <div class="kpi-label">Clutter Reclaimable</div>
          <div class="kpi-value ${Number(insights.clutter_count || 0) > 0 ? "is-warn" : ""}">${escapeHtml(formatBytes(Number(insights.clutter_bytes || 0)))}</div>
          <div class="kpi-sub">${Number(insights.clutter_count || 0).toLocaleString()} flagged photo(s)</div>
        </div>
        <div class="kpi-card gear-kpi-card is-accent-red">
          <div class="kpi-label">Blurry Reclaimable</div>
          <div class="kpi-value ${Number(insights.blurry_count || 0) > 0 ? "is-warn" : ""}">${escapeHtml(formatBytes(Number(insights.blurry_bytes || 0)))}</div>
          <div class="kpi-sub">${Number(insights.blurry_count || 0).toLocaleString()} soft/blurry photo(s)</div>
        </div>
        <div class="kpi-card gear-kpi-card is-accent-green">
          <div class="kpi-label">Smiling Photos</div>
          <div class="kpi-value">${Number(insights.smiling_count || 0).toLocaleString()}</div>
          <div class="kpi-sub">${Number(insights.eye_contact_count || 0).toLocaleString()} with eye contact</div>
        </div>
        <div class="kpi-card gear-kpi-card is-accent-blue">
          <div class="kpi-label">Blinks / Exposure</div>
          <div class="kpi-value">${Number(insights.blink_count || 0).toLocaleString()}</div>
          <div class="kpi-sub">${Number(insights.exposure_issue_count || 0).toLocaleString()} over/underexposed</div>
        </div>
      </div>

      <div class="gear-charts-grid gear-storage-grid">
        <div class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3>${escapeHtml(t("gear.storageByYear", "Storage by Year"))}</h3>
            </div>
            ${yearCount > 0 ? `<span class="gear-card-badge">${yearCount} year${yearCount === 1 ? "" : "s"}</span>` : ""}
          </div>
          ${buildSvgBarChartHtml(storage.by_year, {
            valueKey: "bytes",
            formatVal: (v) => formatBytes(v),
            barClass: "gear-svg-bar is-purple",
            emptyText: "No capture year metadata available.",
            ariaLabel: t("gear.storageByYear", "Storage by Year"),
          })}
        </div>
        <div class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3>${escapeHtml(t("gear.storageByFormat", "Storage by Format"))}</h3>
            </div>
            ${formatCount > 0 ? `<span class="gear-card-badge">${formatCount} format${formatCount === 1 ? "" : "s"}</span>` : ""}
          </div>
          ${buildSvgBarChartHtml(storage.by_format, {
            valueKey: "bytes",
            formatVal: (v) => formatBytes(v),
            barClass: "gear-svg-bar is-green",
            emptyText: "No files in scan.",
            ariaLabel: t("gear.storageByFormat", "Storage by Format"),
          })}
        </div>
      </div>

      <div class="gear-two-col-grid">
        <div class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3 data-help-title="Top People Stats" data-help-body="Shows how often each person appears in photos with smiles, eye contact, or blinks. Click any row to filter. Note: in Full Library mode, group photos where anyone blinked can raise Blink %.">${escapeHtml(t("gear.topPeople", "Top People"))}</h3>
              <span class="set-card-subtitle">(click row to filter)</span>
            </div>
            <span class="gear-card-badge">${topPeople.length.toLocaleString()} ${topPeople.length === 1 ? "person" : "people"}</span>
          </div>
          <div class="gear-table-wrap">
            <table class="gear-table">
              <thead>
                <tr>
                  <th>Person</th>
                  <th class="gear-th-num">Photos</th>
                  <th class="gear-th-num">Smile %</th>
                  <th class="gear-th-num">Eye Contact %</th>
                  <th class="gear-th-num">Blink %</th>
                </tr>
              </thead>
              <tbody>${peopleRowsHtml}</tbody>
            </table>
          </div>
        </div>

        <div class="dash-card gear-card">
          <div class="gear-card-header">
            <div class="gear-card-title-group">
              <h3>${escapeHtml(t("gear.cameraBodies", "Camera Bodies"))}</h3>
              <span class="set-card-subtitle">(click row to filter)</span>
            </div>
            <span class="gear-card-badge">${rawCameras.length.toLocaleString()} camera${rawCameras.length === 1 ? "" : "s"}</span>
          </div>
          <div class="gear-table-wrap">
            <table class="gear-table">
              <thead>
                <tr>
                  <th>Camera</th>
                  <th class="gear-th-num">Shots</th>
                  <th class="gear-th-num">Med. Sharp</th>
                  <th class="gear-th-num">Blurry %</th>
                  <th class="gear-th-num">Size</th>
                </tr>
              </thead>
              <tbody>${cameraRowsHtml}</tbody>
            </table>
          </div>
        </div>
      </div>

      <div class="dash-card gear-card">
        <div class="gear-card-header">
          <div class="gear-card-title-group">
            <h3>${escapeHtml(t("gear.lensPerformance", "Lens Performance Breakdown"))}</h3>
            <span class="set-card-subtitle">(click header to sort &middot; click row to filter)</span>
          </div>
          <span class="gear-card-badge">${rawLenses.length.toLocaleString()} lens${rawLenses.length === 1 ? "" : "es"}</span>
        </div>
        <div class="gear-table-wrap">
          <table class="gear-table">
            <thead>
              <tr>
                <th><button type="button" class="${sortCls("name")}" data-gear-sort="name" title="Sort lenses alphabetically">Lens${arrow("name")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("photo_count")}" data-gear-sort="photo_count" title="Sort by total shot count">Shots${arrow("photo_count")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("median_sharpness")}" data-gear-sort="median_sharpness" title="Sort by median sharpness score">Med. Sharp${arrow("median_sharpness")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("blurry_rate_pct")}" data-gear-sort="blurry_rate_pct" title="Sort by percentage of blurry shots">Blurry %${arrow("blurry_rate_pct")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("blink_rate_pct")}" data-gear-sort="blink_rate_pct" title="Sort by percentage of blink shots">Blink %${arrow("blink_rate_pct")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("best_keeper_rate_pct")}" data-gear-sort="best_keeper_rate_pct" title="Sort by keeper / winner rate">Keeper %${arrow("best_keeper_rate_pct")}</button></th>
                <th class="gear-th-num"><button type="button" class="${sortCls("total_bytes")}" data-gear-sort="total_bytes" title="Sort by total storage size">Size${arrow("total_bytes")}</button></th>
              </tr>
            </thead>
            <tbody>${lensRowsHtml}</tbody>
          </table>
        </div>
      </div>

      <details class="dash-card gear-card dash-collapsible" open>
        <summary class="dash-collapsible-summary">
          <div class="dash-collapsible-summary-main">
            <h3>EXIF Shooting Distributions <span class="set-card-subtitle">(Focal Length &middot; Aperture &middot; Shutter &middot; ISO)</span></h3>
          </div>
          <span class="dash-collapse-chevron" aria-hidden="true">▾</span>
        </summary>
        <div class="dash-collapsible-body">
          <div class="gear-charts-grid">
            <div class="chart-card">
              <h3>Focal Length Distribution <span class="set-card-subtitle">(35mm eq.)</span></h3>
              ${buildSvgBarChartHtml(hists.focal_length, { ariaLabel: "Focal length histogram" })}
            </div>
            <div class="chart-card">
              <h3>Aperture Distribution <span class="set-card-subtitle">(f-stop)</span></h3>
              ${buildSvgBarChartHtml(hists.aperture, { barClass: "gear-svg-bar is-teal", ariaLabel: "Aperture histogram" })}
            </div>
            <div class="chart-card">
              <h3>Shutter Speed Distribution</h3>
              ${buildSvgBarChartHtml(hists.shutter, { barClass: "gear-svg-bar is-green", emptyText: "No shutter speed EXIF data.", ariaLabel: "Shutter speed histogram" })}
            </div>
            <div class="chart-card">
              <h3>ISO Sensitivity Distribution</h3>
              ${buildSvgBarChartHtml(hists.iso, { barClass: "gear-svg-bar is-amber", ariaLabel: "ISO histogram" })}
            </div>
          </div>
        </div>
      </details>

      ${opticalLabView.html}
    </div>
  `;

  bindSourceSwitcher();

  container.querySelectorAll("[data-optlab-lens-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.optlabLensIdx);
      if (Number.isFinite(idx)) {
        renderGearAnalytics(container, data, sortState, onGearFilter, onPersonFilter, {
          ...opticalLabOptions,
          selectedSweetSpotIdx: idx,
        });
      }
    });
  });

  container.querySelector("#btn-optlab-diagnose-blur")?.addEventListener("click", () => {
    opticalLabOptions?.onRunBlurDiagnosis?.();
  });

  container.querySelector("#optlab-v2-lens-select")?.addEventListener("change", (e) => {
    const idx = Number(e.target?.value || 0);
    if (Number.isFinite(idx)) {
      renderGearAnalytics(container, data, sortState, onGearFilter, onPersonFilter, {
        ...opticalLabOptions,
        selectedV2LensIdx: idx,
      });
    }
  });

  container.querySelector("#btn-optlab-v2-sample-af")?.addEventListener("click", () => {
    opticalLabOptions?.onSampleAfHeatmap?.();
  });

  container.querySelectorAll("[data-optlab-filter-lens]").forEach((node) => {
    node.addEventListener("click", () => {
      const lensName = String(node.getAttribute("data-optlab-filter-lens") || "").trim();
      if (lensName && typeof onGearFilter === "function") {
        onGearFilter({ kind: "lens", value: lensName });
      }
    });
  });

  container.querySelectorAll("[data-optlab-sample-idx]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.dataset.optlabSampleIdx);
      const sm = opticalLabView.samples[idx];
      if (sm?.path) {
        opticalLabOptions?.onOpenFile?.(sm.path);
      }
    });
  });

  container.querySelectorAll("[data-gear-sort]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextKey = btn.dataset.gearSort;
      const nextDir = sortKey === nextKey && sortDir === -1 ? "asc" : "desc";
      renderGearAnalytics(container, data, { key: nextKey, dir: nextDir }, onGearFilter, onPersonFilter, opticalLabOptions);
    });
  });

  if (typeof onGearFilter === "function") {
    container.querySelectorAll("[data-gear-filter-kind]").forEach((row) => {
      row.addEventListener("click", () => {
        const kind = row.dataset.gearFilterKind;
        const value = row.dataset.gearFilterValue;
        if (kind && value) {
          onGearFilter({ kind, value });
        }
      });
    });
  }

  if (typeof onPersonFilter === "function") {
    container.querySelectorAll("[data-people-filter-id]").forEach((row) => {
      row.addEventListener("click", () => {
        const pid = row.dataset.peopleFilterId;
        const pname = row.dataset.peopleFilterName || "";
        if (pid) {
          onPersonFilter({ person_id: pid, name: pname });
        }
      });
    });
  }
}
