"""Offline HTML Proofing Gallery & Print Contact Sheet Export for GlassBox Photo.

Generates 100% self-contained, offline, XSS-safe single-file HTML documents with
base64-embedded JPEG thumbnails/previews and zero external network requests.
"""

from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import html
from io import BytesIO
import json
import logging
import os
import threading
from typing import Any

from PIL import Image, ImageOps

from config import APP_NAME
from utils.helpers import win_long_path
from utils.image_io import open_image_safe

logger = logging.getLogger(__name__)

_VALID_LAYOUTS = ("gallery", "contact_sheet")


def _esc(val: Any) -> str:
    """HTML-escapes any value safely (including quotes)."""
    if val is None:
        return ""
    return html.escape(str(val), quote=True)


def _safe_json_for_script(obj: Any) -> str:
    """Serializes JSON safely for embedding inside an HTML <script> tag."""
    raw = json.dumps(obj, ensure_ascii=True, separators=(",", ":"))
    return (
        raw.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _encode_image_data_uri(
    path: str,
    *,
    max_dim: int,
    quality: int,
    bg_rgb: tuple[int, int, int],
) -> tuple[str, int, int]:
    """Opens an image safely, applies EXIF orientation, resizes, and returns (data_uri, w, h)."""
    lp = win_long_path(path)
    if not os.path.isfile(lp):
        raise FileNotFoundError(f"Image file not found: {path}")

    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.LANCZOS)

    with open_image_safe(lp, max_dim=max_dim) as raw_im:
        if getattr(raw_im, "format", None) == "JPEG":
            try:
                raw_im.draft("RGB", (int(max_dim), int(max_dim)))
            except Exception:
                pass
        try:
            im = ImageOps.exif_transpose(raw_im)
        except Exception:
            im = raw_im

        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, bg_rgb)
            canvas.paste(rgba, mask=rgba.split()[-1])
            rgb = canvas
        elif im.mode != "RGB":
            rgb = im.convert("RGB")
        else:
            rgb = im.copy()

        rgb.thumbnail((max_dim, max_dim), resample=resample, reducing_gap=2.0)
        w, h = rgb.size
        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", int(w), int(h)


def _format_stars(rating: Any) -> str:
    try:
        r = int(rating)
    except (TypeError, ValueError):
        return ""
    if r <= 0:
        return ""
    r = min(5, r)
    return "\u2605" * r + "\u2606" * (5 - r)


def _build_exif_parts(item: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    camera = str(item.get("camera") or "").strip()
    lens = str(item.get("lens") or "").strip()
    exif_date = str(item.get("exif_date") or "").strip()
    sharpness = item.get("sharpness")

    if camera:
        parts.append(camera)
    if lens:
        parts.append(lens)
    if exif_date:
        parts.append(exif_date)
    if sharpness is not None and sharpness != "":
        try:
            parts.append(f"Sharpness {float(sharpness):.0f}")
        except (TypeError, ValueError):
            pass
    return parts


def _render_gallery_html(
    rendered: list[dict[str, Any]],
    *,
    title: str,
    include_exif: bool,
    columns: int,
    generated_str: str,
) -> str:
    esc_title = _esc(title)
    esc_gen = _esc(generated_str)
    count = len(rendered)

    storage_seed = f"{title}|{count}|" + "|".join(it["filename"] for it in rendered[:12])
    storage_key = "df_gallery_picks_" + hashlib.sha256(storage_seed.encode("utf-8")).hexdigest()[:12]

    js_items: list[dict[str, Any]] = []
    cards_html: list[str] = []

    for idx, it in enumerate(rendered):
        fn = it["filename"]
        xmp_title = it["xmp_title"]
        stars = it["stars"]
        exif_line = " \u00b7 ".join(it["exif_parts"]) if include_exif else ""
        dims_line = f"{it['width']}\u00d7{it['height']}"

        js_items.append(
            {
                "idx": idx,
                "filename": fn,
                "title": xmp_title,
                "stars": stars,
                "exif": exif_line,
                "dims": dims_line,
                "src": it["data_uri"],
            }
        )

        meta_bits: list[str] = []
        if xmp_title:
            meta_bits.append(f'<div class="card-subtitle">{_esc(xmp_title)}</div>')
        if stars:
            meta_bits.append(f'<div class="card-stars" aria-label="Rating">{_esc(stars)}</div>')
        if include_exif and exif_line:
            meta_bits.append(f'<div class="card-exif">{_esc(exif_line)}</div>')

        cards_html.append(
            f'<article class="card" data-index="{idx}">'
            f'<div class="thumb-wrap" data-open="{idx}" role="button" tabindex="0" '
            f'aria-label="Open {_esc(fn)}">'
            f'<img src="{it["data_uri"]}" alt="{_esc(fn)}" loading="lazy">'
            f"</div>"
            f'<div class="card-body">'
            f'<div class="card-head">'
            f'<div class="card-name" title="{_esc(fn)}">{_esc(fn)}</div>'
            f'<button type="button" class="pick-btn" data-pick="{idx}" '
            f'aria-pressed="false" title="Toggle Pick">\u2606 Pick</button>'
            f"</div>"
            f'{"".join(meta_bits)}'
            f"</div>"
            f"</article>"
        )

    items_json = _safe_json_for_script(js_items)
    storage_key_json = _safe_json_for_script(storage_key)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_title} — {APP_NAME} Proofing Gallery</title>
<style>
:root {{
  --bg: #0b0e14;
  --surface: #141923;
  --surface-2: #1c2433;
  --border: #283246;
  --text: #e6ecf5;
  --muted: #93a1b8;
  --accent: #4f8cff;
  --gold: #f5b942;
  --cols: {columns};
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.45;
}}
header.topbar {{
  position: sticky;
  top: 0;
  z-index: 20;
  background: rgba(11, 14, 20, 0.94);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--border);
  padding: 14px 20px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}}
.brand h1 {{
  margin: 0;
  font-size: 1.15rem;
  font-weight: 600;
}}
.brand .sub {{
  color: var(--muted);
  font-size: 0.82rem;
  margin-top: 2px;
}}
.controls {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}}
.btn {{
  background: var(--surface-2);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 7px 12px;
  font-size: 0.86rem;
  cursor: pointer;
  transition: background 0.15s, border-color 0.15s;
}}
.btn:hover {{ background: #253045; border-color: #3a4a68; }}
.btn.active {{
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}}
.btn.primary {{
  background: #1f355c;
  border-color: var(--accent);
  color: #dbe8ff;
}}
.btn.primary:hover {{ background: #29467a; }}
main {{
  padding: 20px;
  max-width: 1800px;
  margin: 0 auto;
}}
.grid {{
  display: grid;
  grid-template-columns: repeat(var(--cols), minmax(0, 1fr));
  gap: 16px;
}}
@media (max-width: 1200px) {{ .grid {{ grid-template-columns: repeat(3, minmax(0, 1fr)); }} }}
@media (max-width: 820px) {{ .grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
@media (max-width: 520px) {{ .grid {{ grid-template-columns: 1fr; }} }}
.card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition: transform 0.14s, border-color 0.14s;
}}
.card.picked {{
  border-color: var(--gold);
  box-shadow: 0 0 0 1px rgba(245, 185, 66, 0.35);
}}
.card.hidden {{ display: none; }}
.thumb-wrap {{
  aspect-ratio: 4 / 3;
  background: #07090d;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  cursor: zoom-in;
}}
.thumb-wrap img {{
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}}
.card-body {{
  padding: 10px 12px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}}
.card-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}}
.card-name {{
  font-size: 0.86rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.pick-btn {{
  flex-shrink: 0;
  background: transparent;
  color: var(--muted);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 3px 8px;
  font-size: 0.78rem;
  cursor: pointer;
}}
.pick-btn:hover {{ color: var(--gold); border-color: var(--gold); }}
.pick-btn.picked {{
  background: rgba(245, 185, 66, 0.16);
  color: var(--gold);
  border-color: var(--gold);
  font-weight: 600;
}}
.card-subtitle {{
  font-size: 0.8rem;
  color: #cbd5e1;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.card-stars {{
  font-size: 0.8rem;
  color: var(--gold);
  letter-spacing: 1px;
}}
.card-exif {{
  font-size: 0.75rem;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.empty-msg {{
  display: none;
  text-align: center;
  color: var(--muted);
  padding: 48px 16px;
  font-size: 0.95rem;
}}
.empty-msg.visible {{ display: block; }}
.lightbox {{
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(5, 7, 11, 0.95);
  display: none;
  flex-direction: column;
}}
.lightbox.open {{ display: flex; }}
.lb-top {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 18px;
  border-bottom: 1px solid var(--border);
  gap: 12px;
}}
.lb-title {{ font-weight: 600; font-size: 0.95rem; }}
.lb-actions {{ display: flex; align-items: center; gap: 8px; }}
.lb-stage {{
  flex: 1;
  min-height: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  position: relative;
  padding: 16px 56px;
}}
.lb-stage img {{
  max-width: 100%;
  max-height: 100%;
  object-fit: contain;
  border-radius: 4px;
}}
.lb-nav {{
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  background: rgba(20, 25, 35, 0.85);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 50%;
  width: 42px;
  height: 42px;
  font-size: 1.25rem;
  cursor: pointer;
}}
.lb-nav:hover {{ background: #273349; }}
.lb-prev {{ left: 12px; }}
.lb-next {{ right: 12px; }}
.lb-foot {{
  padding: 10px 18px;
  border-top: 1px solid var(--border);
  color: var(--muted);
  font-size: 0.82rem;
  display: flex;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}}
.toast {{
  position: fixed;
  bottom: 20px;
  right: 20px;
  z-index: 120;
  background: #1c2433;
  color: var(--text);
  border: 1px solid var(--accent);
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 0.86rem;
  opacity: 0;
  pointer-events: none;
  transition: opacity 0.2s;
}}
.toast.show {{ opacity: 1; }}
</style>
</head>
<body>
<header class="topbar">
  <div class="brand">
    <h1>{esc_title}</h1>
    <div class="sub">{count} photo{"s" if count != 1 else ""} &middot; Offline Proofing Gallery &middot; {esc_gen}</div>
  </div>
  <div class="controls">
    <button type="button" class="btn active" id="filterAll">All ({count})</button>
    <button type="button" class="btn" id="filterPicks">\u2605 Picks (<span id="picksCount">0</span>)</button>
    <button type="button" class="btn primary" id="copyPicksBtn">Copy Selected Filenames</button>
  </div>
</header>
<main>
  <div class="grid" id="galleryGrid">
    {"".join(cards_html)}
  </div>
  <div class="empty-msg" id="emptyMsg">No photos marked as Picks yet. Click \u2606 Pick on any photo to select it.</div>
</main>
<div class="lightbox" id="lightbox" role="dialog" aria-modal="true" aria-label="Photo Lightbox">
  <div class="lb-top">
    <div class="lb-title" id="lbTitle"></div>
    <div class="lb-actions">
      <button type="button" class="pick-btn" id="lbPickBtn">\u2606 Pick</button>
      <button type="button" class="btn" id="lbCloseBtn">Close (Esc)</button>
    </div>
  </div>
  <div class="lb-stage">
    <button type="button" class="lb-nav lb-prev" id="lbPrevBtn" aria-label="Previous">&#8592;</button>
    <img id="lbImg" src="" alt="">
    <button type="button" class="lb-nav lb-next" id="lbNextBtn" aria-label="Next">&#8594;</button>
  </div>
  <div class="lb-foot">
    <div id="lbMeta"></div>
    <div id="lbCounter"></div>
  </div>
</div>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<script>
(function() {{
  "use strict";
  var ITEMS = {items_json};
  var STORAGE_KEY = {storage_key_json};
  var picks = new Set();
  var filterMode = "all";
  var currentIdx = -1;
  var toastTimer = null;

  try {{
    var saved = localStorage.getItem(STORAGE_KEY);
    if (saved) {{
      var parsed = JSON.parse(saved);
      if (Array.isArray(parsed)) {{
        parsed.forEach(function(n) {{
          if (typeof n === "number" && n >= 0 && n < ITEMS.length) picks.add(n);
        }});
      }}
    }}
  }} catch (_e) {{}}

  function savePicks() {{
    try {{
      localStorage.setItem(STORAGE_KEY, JSON.stringify(Array.from(picks)));
    }} catch (_e) {{}}
  }}

  function showToast(msg) {{
    var el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function() {{ el.classList.remove("show"); }}, 2200);
  }}

  function visibleIndices() {{
    var out = [];
    for (var i = 0; i < ITEMS.length; i++) {{
      if (filterMode === "all" || picks.has(i)) out.push(i);
    }}
    return out;
  }}

  function syncUI() {{
    document.getElementById("picksCount").textContent = String(picks.size);
    var cards = document.querySelectorAll(".card");
    var visibleCount = 0;
    cards.forEach(function(card) {{
      var idx = Number(card.getAttribute("data-index"));
      var isPicked = picks.has(idx);
      card.classList.toggle("picked", isPicked);
      var show = filterMode === "all" || isPicked;
      card.classList.toggle("hidden", !show);
      if (show) visibleCount++;
      var btn = card.querySelector(".pick-btn");
      if (btn) {{
        btn.classList.toggle("picked", isPicked);
        btn.setAttribute("aria-pressed", isPicked ? "true" : "false");
        btn.textContent = isPicked ? "\u2605 Pick" : "\u2606 Pick";
      }}
    }});
    document.getElementById("emptyMsg").classList.toggle("visible", visibleCount === 0);
    document.getElementById("filterAll").classList.toggle("active", filterMode === "all");
    document.getElementById("filterPicks").classList.toggle("active", filterMode === "picks");
    if (currentIdx >= 0) renderLightbox();
  }}

  function togglePick(idx) {{
    if (picks.has(idx)) picks.delete(idx);
    else picks.add(idx);
    savePicks();
    syncUI();
  }}

  function renderLightbox() {{
    if (currentIdx < 0 || currentIdx >= ITEMS.length) return;
    var item = ITEMS[currentIdx];
    document.getElementById("lbTitle").textContent = item.filename + (item.title ? " — " + item.title : "");
    var img = document.getElementById("lbImg");
    img.src = item.src;
    img.alt = item.filename;
    var metaParts = [];
    if (item.stars) metaParts.push(item.stars);
    if (item.exif) metaParts.push(item.exif);
    if (item.dims) metaParts.push(item.dims);
    document.getElementById("lbMeta").textContent = metaParts.join(" \u00b7 ");
    document.getElementById("lbCounter").textContent = (currentIdx + 1) + " / " + ITEMS.length;
    var lbPick = document.getElementById("lbPickBtn");
    var isPicked = picks.has(currentIdx);
    lbPick.classList.toggle("picked", isPicked);
    lbPick.textContent = isPicked ? "\u2605 Pick" : "\u2606 Pick";
  }}

  function openLightbox(idx) {{
    currentIdx = idx;
    renderLightbox();
    document.getElementById("lightbox").classList.add("open");
  }}

  function closeLightbox() {{
    currentIdx = -1;
    document.getElementById("lightbox").classList.remove("open");
  }}

  function stepLightbox(delta) {{
    var list = visibleIndices();
    if (!list.length) return;
    var pos = list.indexOf(currentIdx);
    if (pos === -1) {{
      currentIdx = list[0];
    }} else {{
      currentIdx = list[(pos + delta + list.length) % list.length];
    }}
    renderLightbox();
  }}

  function copySelectedFilenames() {{
    var names = [];
    for (var i = 0; i < ITEMS.length; i++) {{
      if (picks.has(i)) names.push(ITEMS[i].filename);
    }}
    if (!names.length) {{
      showToast("No Picks selected. Click \u2606 Pick on photos first.");
      return;
    }}
    var text = names.join("\\n");
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {{
      navigator.clipboard.writeText(text).then(
        function() {{ showToast("Copied " + names.length + " filename(s) to clipboard."); }},
        function() {{ fallbackCopy(text, names.length); }}
      );
    }} else {{
      fallbackCopy(text, names.length);
    }}
  }}

  function fallbackCopy(text, count) {{
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    document.body.appendChild(ta);
    ta.select();
    try {{
      document.execCommand("copy");
      showToast("Copied " + count + " filename(s) to clipboard.");
    }} catch (_e) {{
      showToast("Copy failed — please copy manually.");
    }}
    document.body.removeChild(ta);
  }}

  document.getElementById("galleryGrid").addEventListener("click", function(ev) {{
    var pickEl = ev.target.closest("[data-pick]");
    if (pickEl) {{
      ev.stopPropagation();
      togglePick(Number(pickEl.getAttribute("data-pick")));
      return;
    }}
    var openEl = ev.target.closest("[data-open]");
    if (openEl) {{
      openLightbox(Number(openEl.getAttribute("data-open")));
    }}
  }});

  document.getElementById("galleryGrid").addEventListener("keydown", function(ev) {{
    if (ev.key === "Enter" || ev.key === " ") {{
      var openEl = ev.target.closest("[data-open]");
      if (openEl) {{
        ev.preventDefault();
        openLightbox(Number(openEl.getAttribute("data-open")));
      }}
    }}
  }});

  document.getElementById("filterAll").addEventListener("click", function() {{
    filterMode = "all";
    syncUI();
  }});
  document.getElementById("filterPicks").addEventListener("click", function() {{
    filterMode = "picks";
    syncUI();
  }});
  document.getElementById("copyPicksBtn").addEventListener("click", copySelectedFilenames);
  document.getElementById("lbCloseBtn").addEventListener("click", closeLightbox);
  document.getElementById("lbPrevBtn").addEventListener("click", function() {{ stepLightbox(-1); }});
  document.getElementById("lbNextBtn").addEventListener("click", function() {{ stepLightbox(1); }});
  document.getElementById("lbPickBtn").addEventListener("click", function() {{
    if (currentIdx >= 0) togglePick(currentIdx);
  }});
  document.getElementById("lightbox").addEventListener("click", function(ev) {{
    if (ev.target.id === "lightbox") closeLightbox();
  }});
  document.addEventListener("keydown", function(ev) {{
    if (currentIdx < 0) return;
    if (ev.key === "Escape") closeLightbox();
    else if (ev.key === "ArrowLeft") stepLightbox(-1);
    else if (ev.key === "ArrowRight") stepLightbox(1);
    else if (ev.key === "p" || ev.key === "P") togglePick(currentIdx);
  }});

  syncUI();
}})();
</script>
</body>
</html>
"""


def _render_contact_sheet_html(
    rendered: list[dict[str, Any]],
    *,
    title: str,
    include_exif: bool,
    columns: int,
    generated_str: str,
) -> str:
    esc_title = _esc(title)
    esc_gen = _esc(generated_str)
    count = len(rendered)

    tiles_html: list[str] = []
    for idx, it in enumerate(rendered, start=1):
        fn = it["filename"]
        xmp_title = it["xmp_title"]
        stars = it["stars"]
        exif_line = " \u00b7 ".join(it["exif_parts"]) if include_exif else ""

        extra_lines: list[str] = []
        if xmp_title:
            extra_lines.append(f'<div class="tile-title">{_esc(xmp_title)}</div>')
        if stars:
            extra_lines.append(f'<div class="tile-stars">{_esc(stars)}</div>')
        if include_exif and exif_line:
            extra_lines.append(f'<div class="tile-exif">{_esc(exif_line)}</div>')

        tiles_html.append(
            f'<figure class="tile">'
            f'<div class="frame">'
            f'<img src="{it["data_uri"]}" alt="{_esc(fn)}">'
            f"</div>"
            f'<figcaption class="caption">'
            f'<div class="tile-name"><span class="idx">{idx:02d}.</span> {_esc(fn)}</div>'
            f'{"".join(extra_lines)}'
            f"</figcaption>"
            f"</figure>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc_title} — {APP_NAME} Contact Sheet</title>
<style>
:root {{
  --cols: {columns};
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: #ffffff;
  color: #111827;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.35;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}
.sheet-header {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 24px;
  border-bottom: 1px solid #d1d5db;
}}
.sheet-header h1 {{
  margin: 0;
  font-size: 1.2rem;
  font-weight: 700;
  color: #111827;
}}
.sheet-meta {{
  font-size: 0.82rem;
  color: #4b5563;
  margin-top: 2px;
}}
.print-btn {{
  background: #111827;
  color: #ffffff;
  border: 1px solid #111827;
  border-radius: 6px;
  padding: 8px 14px;
  font-size: 0.86rem;
  font-weight: 600;
  cursor: pointer;
}}
.print-btn:hover {{ background: #374151; }}
.sheet-grid {{
  display: grid;
  grid-template-columns: repeat(var(--cols), minmax(0, 1fr));
  gap: 14px;
  padding: 20px 24px 28px;
}}
.tile {{
  margin: 0;
  border: 1px solid #e5e7eb;
  border-radius: 6px;
  padding: 8px;
  background: #ffffff;
  break-inside: avoid;
  page-break-inside: avoid;
  display: flex;
  flex-direction: column;
  gap: 6px;
}}
.frame {{
  aspect-ratio: 4 / 3;
  background: #f8fafc;
  border: 1px solid #f1f5f9;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}}
.frame img {{
  width: 100%;
  height: 100%;
  object-fit: contain;
  display: block;
}}
.caption {{
  font-size: 0.74rem;
  color: #1f2937;
}}
.tile-name {{
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-name .idx {{
  color: #6b7280;
  font-weight: 500;
}}
.tile-title {{
  color: #374151;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
.tile-stars {{
  color: #b45309;
  font-size: 0.72rem;
  letter-spacing: 0.5px;
}}
.tile-exif {{
  color: #6b7280;
  font-size: 0.68rem;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}}
@page {{
  margin: 12mm;
}}
@media print {{
  .no-print {{ display: none !important; }}
  .sheet-header {{
    padding: 0 0 8px 0;
    margin-bottom: 10px;
  }}
  .sheet-grid {{
    padding: 0;
    gap: 10px;
  }}
  .tile {{
    border-color: #d1d5db;
    padding: 5px;
  }}
}}
</style>
</head>
<body>
<header class="sheet-header">
  <div>
    <h1>{esc_title}</h1>
    <div class="sheet-meta">{count} photo{"s" if count != 1 else ""} &middot; Print Contact Sheet &middot; {esc_gen}</div>
  </div>
  <button type="button" class="print-btn no-print" onclick="window.print()">Print / Save as PDF</button>
</header>
<main class="sheet-grid">
  {"".join(tiles_html)}
</main>
</body>
</html>
"""


def export_offline_gallery(
    items: list[dict[str, Any]],
    output_path: str,
    *,
    title: str = "Photo Selection",
    layout: str = "gallery",
    max_dim: int = 1400,
    quality: int = 82,
    include_exif: bool = True,
    columns: int = 4,
) -> dict[str, Any]:
    """Exports a list of photo items to a 100% offline, XSS-safe HTML proofing gallery or print contact sheet.

    Args:
        items: List of dicts, each requiring ``path`` and optionally ``filename``,
            ``camera``, ``lens``, ``exif_date``, ``xmp_rating``, ``xmp_title``, ``sharpness``.
        output_path: Destination ``.html`` file path.
        title: Document heading/title.
        layout: ``"gallery"`` (dark interactive proofing gallery) or ``"contact_sheet"`` (print-ready white sheet).
        max_dim: Max width/height in pixels for embedded JPEGs (clamped 320..2000).
        quality: JPEG quality (clamped 55..95).
        include_exif: Whether to render camera/lens/date/sharpness captions.
        columns: Grid column count (clamped 2..6).

    Returns:
        Dict with ``saved_path``, ``filename``, ``count``, ``layout``, ``size_bytes``.
    """
    eff_layout = str(layout or "gallery").strip().lower()
    if eff_layout not in _VALID_LAYOUTS:
        raise ValueError(f"Unsupported gallery layout '{layout}'; expected one of {_VALID_LAYOUTS}.")

    eff_title = str(title or "Photo Selection").strip() or "Photo Selection"
    eff_max_dim = max(320, min(2000, int(max_dim)))
    eff_quality = max(55, min(95, int(quality)))
    eff_cols = max(2, min(6, int(columns)))
    bg_rgb = (255, 255, 255) if eff_layout == "contact_sheet" else (11, 14, 20)

    rendered: list[dict[str, Any]] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        p = str(raw.get("path") or "").strip()
        if not p:
            continue
        try:
            data_uri, w, h = _encode_image_data_uri(
                p,
                max_dim=eff_max_dim,
                quality=eff_quality,
                bg_rgb=bg_rgb,
            )
        except Exception as exc:
            logger.warning("Gallery export skipped unreadable image %s: %s", p, exc)
            continue

        fn = str(raw.get("filename") or "").strip() or os.path.basename(p)
        rendered.append(
            {
                "path": p,
                "filename": fn,
                "xmp_title": str(raw.get("xmp_title") or "").strip(),
                "stars": _format_stars(raw.get("xmp_rating")),
                "exif_parts": _build_exif_parts(raw),
                "data_uri": data_uri,
                "width": w,
                "height": h,
            }
        )

    if not rendered:
        raise ValueError("No readable images available to export.")

    generated_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    if eff_layout == "contact_sheet":
        html_doc = _render_contact_sheet_html(
            rendered,
            title=eff_title,
            include_exif=bool(include_exif),
            columns=eff_cols,
            generated_str=generated_str,
        )
    else:
        html_doc = _render_gallery_html(
            rendered,
            title=eff_title,
            include_exif=bool(include_exif),
            columns=eff_cols,
            generated_str=generated_str,
        )

    abs_out = os.path.abspath(output_path)
    parent_dir = os.path.dirname(abs_out)
    if parent_dir:
        os.makedirs(win_long_path(parent_dir), exist_ok=True)

    tmp_path = f"{abs_out}.{os.getpid()}.{threading.get_ident()}.tmp"
    lp_tmp = win_long_path(tmp_path)
    lp_out = win_long_path(abs_out)
    encoded_bytes = html_doc.encode("utf-8")
    try:
        with open(lp_tmp, "wb") as fh:
            fh.write(encoded_bytes)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(lp_tmp, lp_out)
    finally:
        if os.path.isfile(lp_tmp):
            try:
                os.remove(lp_tmp)
            except OSError:
                pass

    return {
        "saved_path": abs_out,
        "filename": os.path.basename(abs_out),
        "count": len(rendered),
        "layout": eff_layout,
        "size_bytes": len(encoded_bytes),
    }
