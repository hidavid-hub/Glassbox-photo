/* Early startup watchdog (CSP-safe: zero inline JS, runs before module scripts). */
(function installDupFinderBootGuard() {
  let firstError = "";

  function recordError(msg) {
    if (!firstError && msg) {
      firstError = String(msg).slice(0, 320);
    }
  }

  window.addEventListener("error", function onEarlyError(ev) {
    if (window.__dupfinderBooted === true) return;
    const msg = (ev && (ev.message || (ev.error && ev.error.message))) || "Script load error";
    const src = ev && ev.filename ? String(ev.filename).split("/").pop() : "";
    const loc = src ? " (" + src + (ev.lineno ? ":" + ev.lineno : "") + ")" : "";
    recordError(msg + loc);
  });

  window.addEventListener("unhandledrejection", function onEarlyRejection(ev) {
    if (window.__dupfinderBooted === true) return;
    const reason = ev && ev.reason;
    const msg = typeof reason === "string"
      ? reason
      : (reason && reason.message) || "Unhandled module rejection";
    recordError(msg);
  });

  window.setTimeout(function verifyBootComplete() {
    if (window.__dupfinderBooted === true) return;
    if (!document.body || document.getElementById("boot-guard-banner")) return;

    const banner = document.createElement("div");
    banner.id = "boot-guard-banner";
    banner.setAttribute("role", "alert");
    banner.style.position = "fixed";
    banner.style.top = "12px";
    banner.style.left = "50%";
    banner.style.transform = "translateX(-50%)";
    banner.style.zIndex = "99999";
    banner.style.maxWidth = "680px";
    banner.style.width = "calc(100% - 32px)";
    banner.style.padding = "12px 16px";
    banner.style.borderRadius = "10px";
    banner.style.background = "#7f1d1d";
    banner.style.border = "1px solid #ef4444";
    banner.style.color = "#fef2f2";
    banner.style.boxShadow = "0 12px 32px rgba(0, 0, 0, 0.55)";
    banner.style.display = "flex";
    banner.style.alignItems = "center";
    banner.style.justifyContent = "space-between";
    banner.style.gap = "12px";
    banner.style.fontFamily = "system-ui, -apple-system, Segoe UI, sans-serif";
    banner.style.fontSize = "13px";

    const msgWrap = document.createElement("div");
    const titleEl = document.createElement("strong");
    titleEl.textContent = "GlassBox Photo UI failed to start: ";
    const detailEl = document.createElement("span");
    detailEl.textContent = firstError || "Frontend modules did not initialize within 3.5s.";
    msgWrap.appendChild(titleEl);
    msgWrap.appendChild(detailEl);

    const reloadBtn = document.createElement("button");
    reloadBtn.type = "button";
    reloadBtn.textContent = "Reload";
    reloadBtn.style.padding = "5px 12px";
    reloadBtn.style.borderRadius = "6px";
    reloadBtn.style.border = "1px solid rgba(255,255,255,0.3)";
    reloadBtn.style.background = "rgba(255,255,255,0.14)";
    reloadBtn.style.color = "#ffffff";
    reloadBtn.style.cursor = "pointer";
    reloadBtn.style.flexShrink = "0";
    reloadBtn.addEventListener("click", function () {
      window.location.reload();
    });

    banner.appendChild(msgWrap);
    banner.appendChild(reloadBtn);
    document.body.appendChild(banner);
  }, 3500);
})();
