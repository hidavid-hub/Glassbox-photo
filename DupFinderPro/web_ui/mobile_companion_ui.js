/**
 * GlassBox Photo — Desktop Phone / Tablet Pairing (Offline QR) Controller
 * Zero-build ES module, strict CSP compliant (zero inline JS, zero native alerts).
 */
import { apiFetch, escapeHtml, showToast } from "./utils.js";

export function createMobileCompanionController({
  el,
  closeOtherOverlays = null,
}) {
  let _pollTimer = null;
  let _busy = false;

  function _formatTimeAgo(ts) {
    if (!ts) return "";
    const diff = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts)));
    if (diff < 10) return "just now";
    if (diff < 60) return `${diff}s ago`;
    const mins = Math.floor(diff / 60);
    if (mins < 60) return `${mins}m ago`;
    return `${Math.floor(mins / 60)}h ago`;
  }

  function _formatTtl(sec) {
    const s = Math.max(0, Number(sec || 0));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, "0")}`;
  }

  function renderStatus(status) {
    const running = Boolean(status?.running);
    const devices = Array.isArray(status?.devices) ? status.devices : [];
    const ips = Array.isArray(status?.available_ips) ? status.available_ips : [];

    // Topbar indicator dot
    if (el.mobilePairingDot) {
      el.mobilePairingDot.classList.toggle("hidden", !running);
    }
    if (el.btnOpenMobilePairing) {
      el.btnOpenMobilePairing.classList.toggle("active", running);
    }

    // Status pill
    if (el.mobilePairStatusPill) {
      if (running) {
        el.mobilePairStatusPill.textContent = `Active · ${status.bind_ip}:${status.port}`;
        el.mobilePairStatusPill.className = "selection-pill has-selection";
      } else {
        el.mobilePairStatusPill.textContent = "Off (127.0.0.1 only)";
        el.mobilePairStatusPill.className = "selection-pill";
      }
    }

    // IP adapter dropdown
    if (el.selectMobilePairIp) {
      const prevVal = el.selectMobilePairIp.value;
      if (ips.length === 0) {
        el.selectMobilePairIp.innerHTML = `<option value="">No local Wi-Fi / LAN IP detected</option>`;
      } else {
        el.selectMobilePairIp.innerHTML = ips
          .map((item) => `<option value="${escapeHtml(item.ip)}">${escapeHtml(item.label || item.ip)}</option>`)
          .join("");
        const preferred = running && status.bind_ip
          ? status.bind_ip
          : (ips.some((i) => i.ip === prevVal) ? prevVal : ips[0].ip);
        el.selectMobilePairIp.value = preferred;
      }
      el.selectMobilePairIp.disabled = running || _busy;
    }

    // Start / Stop buttons
    if (el.btnMobilePairStart) {
      el.btnMobilePairStart.classList.toggle("hidden", running);
      el.btnMobilePairStart.disabled = _busy || ips.length === 0;
    }
    if (el.btnMobilePairStop) {
      el.btnMobilePairStop.classList.toggle("hidden", !running);
      el.btnMobilePairStop.disabled = _busy;
    }

    // QR Stage
    if (el.mobilePairQrStage) {
      el.mobilePairQrStage.classList.toggle("hidden", !running);
    }
    if (running) {
      const hasToken = Boolean(status?.token_active && status?.qr_svg_data_uri);
      if (el.mobilePairQrImg) {
        if (hasToken) {
          el.mobilePairQrImg.src = status.qr_svg_data_uri;
          el.mobilePairQrImg.classList.remove("hidden");
        } else {
          el.mobilePairQrImg.classList.add("hidden");
        }
      }
      if (el.mobilePairQrExpired) {
        el.mobilePairQrExpired.classList.toggle("hidden", hasToken);
      }
      if (el.inputMobilePairUrl) {
        el.inputMobilePairUrl.value = hasToken ? (status.pair_url || "") : (status.url || "");
      }
      if (el.mobilePairTtl) {
        el.mobilePairTtl.textContent = hasToken
          ? `One-time token · expires in ${_formatTtl(status.token_expires_in_sec)}`
          : "Token consumed or expired — click New QR to pair another device.";
      }
    }

    // Import folder & live Phone -> PC import stats
    if (el.inputMobileImportDir && typeof status?.import_dir === "string") {
      el.inputMobileImportDir.value = status.import_dir;
    }
    if (el.mobileImportStatsPill) {
      const imp = Number(status?.import_stats?.imported || 0);
      const dup = Number(status?.import_stats?.duplicates_skipped || 0);
      el.mobileImportStatsPill.textContent = dup > 0
        ? `${imp} imported · ${dup} dup skipped`
        : `${imp} imported`;
      el.mobileImportStatsPill.classList.toggle("has-selection", imp > 0);
    }

    // Connected devices list
    if (el.mobilePairDeviceCount) {
      el.mobilePairDeviceCount.textContent = String(devices.length);
    }
    if (el.btnMobilePairDisconnectAll) {
      el.btnMobilePairDisconnectAll.disabled = _busy || devices.length === 0;
    }
    if (el.mobilePairDevicesList) {
      if (devices.length === 0) {
        el.mobilePairDevicesList.innerHTML = `<div class="settings-hint">No phones or tablets connected yet.</div>`;
      } else {
        el.mobilePairDevicesList.innerHTML = devices
          .map(
            (d) => `
              <div class="mobile-pair-device-row">
                <div class="mobile-pair-device-meta">
                  <strong>${escapeHtml(d.device_label || "Mobile Device")}</strong>
                  <span>${escapeHtml(d.remote_ip || "")} &middot; active ${_formatTimeAgo(d.last_seen)}</span>
                </div>
                <button type="button" class="btn btn-danger-soft btn-xs" data-disconnect-device="${escapeHtml(d.device_id)}">Disconnect</button>
              </div>
            `
          )
          .join("");
      }
    }
  }

  async function refreshStatus() {
    try {
      const st = await apiFetch("/api/mobile-companion/status");
      renderStatus(st);
    } catch {
      // Silent during background poll
    }
  }

  function _startPolling() {
    _stopPolling();
    _pollTimer = window.setInterval(() => {
      if (el.mobilePairingModal && !el.mobilePairingModal.classList.contains("hidden")) {
        refreshStatus();
      } else {
        _stopPolling();
      }
    }, 3000);
  }

  function _stopPolling() {
    if (_pollTimer !== null) {
      window.clearInterval(_pollTimer);
      _pollTimer = null;
    }
  }

  async function openModal() {
    if (typeof closeOtherOverlays === "function") closeOtherOverlays("mobile-pairing");
    if (!el.mobilePairingModal) return;
    el.mobilePairingModal.classList.remove("hidden");
    await refreshStatus();
    _startPolling();
  }

  function closeModal() {
    _stopPolling();
    el.mobilePairingModal?.classList.add("hidden");
  }

  async function startPairing() {
    if (_busy) return;
    _busy = true;
    try {
      const bindIp = el.selectMobilePairIp?.value || null;
      const st = await apiFetch("/api/mobile-companion/start", {
        method: "POST",
        body: { bind_ip: bindIp },
      });
      renderStatus(st);
      showToast(`Phone pairing ready on ${st.bind_ip}:${st.port}`, "success");
    } catch (err) {
      showToast(`Could not start LAN pairing: ${err.message}`, "error");
    } finally {
      _busy = false;
      await refreshStatus();
    }
  }

  async function stopPairing() {
    if (_busy) return;
    _busy = true;
    try {
      const st = await apiFetch("/api/mobile-companion/stop", { method: "POST" });
      renderStatus(st);
      showToast("Phone pairing stopped (returned to 127.0.0.1 only).", "info");
    } catch (err) {
      showToast(`Failed to stop LAN pairing: ${err.message}`, "error");
    } finally {
      _busy = false;
    }
  }

  async function regenerateToken() {
    if (_busy) return;
    _busy = true;
    try {
      const st = await apiFetch("/api/mobile-companion/regenerate-token", { method: "POST" });
      renderStatus(st);
      showToast("Fresh one-time QR code generated.", "success");
    } catch (err) {
      showToast(`Failed to generate new QR: ${err.message}`, "error");
    } finally {
      _busy = false;
    }
  }

  async function disconnectAll() {
    if (_busy) return;
    _busy = true;
    try {
      const st = await apiFetch("/api/mobile-companion/disconnect-all", { method: "POST" });
      renderStatus(st);
      showToast("All paired mobile devices disconnected.", "info");
    } catch (err) {
      showToast(`Disconnect failed: ${err.message}`, "error");
    } finally {
      _busy = false;
    }
  }

  async function disconnectDevice(deviceId) {
    if (!deviceId || _busy) return;
    _busy = true;
    try {
      const st = await apiFetch(`/api/mobile-companion/devices/${encodeURIComponent(deviceId)}`, {
        method: "DELETE",
      });
      renderStatus(st);
      showToast("Device disconnected.", "info");
    } catch (err) {
      showToast(`Disconnect failed: ${err.message}`, "error");
    } finally {
      _busy = false;
    }
  }

  async function copyPairingUrl() {
    const val = el.inputMobilePairUrl?.value || "";
    if (!val) return;
    try {
      await navigator.clipboard.writeText(val);
      showToast("Pairing URL copied to clipboard.", "success");
    } catch {
      showToast("Copy failed — select and copy the URL manually.", "warning");
    }
  }

  async function browseImportDir() {
    if (_busy) return;
    try {
      const pick = await apiFetch("/api/dialog/folder", { method: "POST" });
      if (!pick?.path) return;
      const st = await apiFetch("/api/mobile-companion/import-dir", {
        method: "POST",
        body: { path: pick.path },
      });
      renderStatus(st);
      showToast(`Phone import folder set to ${st.import_dir}`, "success");
    } catch (err) {
      showToast(`Could not set import folder: ${err.message}`, "error");
    }
  }

  function bindEvents() {
    el.btnOpenMobilePairing?.addEventListener("click", () => openModal());
    el.btnMobilePairCloseX?.addEventListener("click", () => closeModal());
    el.btnMobilePairClose?.addEventListener("click", () => closeModal());
    el.btnMobileImportBrowse?.addEventListener("click", () => browseImportDir());
    el.mobilePairingModal?.addEventListener("click", (e) => {
      if (e.target === el.mobilePairingModal) closeModal();
    });
    el.btnMobilePairStart?.addEventListener("click", () => startPairing());
    el.btnMobilePairStop?.addEventListener("click", () => stopPairing());
    el.btnMobilePairRegen?.addEventListener("click", () => regenerateToken());
    el.btnMobilePairRegenInline?.addEventListener("click", () => regenerateToken());
    el.btnMobilePairDisconnectAll?.addEventListener("click", () => disconnectAll());
    el.btnMobilePairCopy?.addEventListener("click", () => copyPairingUrl());
    el.mobilePairDevicesList?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-disconnect-device]");
      if (!btn) return;
      const devId = btn.getAttribute("data-disconnect-device");
      if (devId) disconnectDevice(devId);
    });
  }

  return {
    bindEvents,
    openModal,
    closeModal,
    refreshStatus,
  };
}
