"""Read-Only RawTherapee (`.pp3`) & ART (`.arp`) Sidecar Adapter (v9.20.0).

Invariants:
- 100% read-only: NEVER creates, modifies, or deletes `.pp3`, `.arp`, or original media files.
- Pure Python stdlib (`configparser` / safe line parser); handles UTF-8 BOM, comments, and
  both `IMG_1234.ARW.pp3` / `IMG_1234.pp3` (and `.arp`) sidecar naming conventions.
- Detects real develop edits (exposure compensation, crop, rotation, B&W, tone curves,
  sharpening, local edits, film simulation, etc.) while ignoring untouched default profiles.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

# RawTherapee & ART ColorLabel codes (0=None, 1=Red, 2=Yellow, 3=Green, 4=Blue, 5=Purple)
_RT_COLOR_LABEL_MAP: dict[int, str] = {
    0: "",
    1: "Red",
    2: "Yellow",
    3: "Green",
    4: "Blue",
    5: "Purple",
}

# Sections where `Enabled=true` indicates a real user develop edit
_DEVELOP_ENABLED_SECTIONS: frozenset[str] = frozenset(
    {
        "crop",
        "black & white",
        "black and white",
        "bw",
        "sharpening",
        "local contrast",
        "tone mapping",
        "film simulation",
        "color toning",
        "color correction",
        "log encoding",
        "perspective",
        "vignetting correction",
        "graduated filter",
        "dehaze",
        "soft light",
        "retrinex",
        "retinex",
        "wavelet",
        "vibrance",
        "channel mixer",
        "hsv equalizer",
        "rgb curves",
        "lab adjustments",
        "spot removal",
        "local editing",
    }
)

# Specific (section, key) numeric pairs where a non-zero value indicates a real develop edit
_NONZERO_EDIT_KEYS: tuple[tuple[str, str], ...] = (
    ("exposure", "compensation"),
    ("exposure", "brightness"),
    ("exposure", "contrast"),
    ("exposure", "saturation"),
    ("exposure", "black"),
    ("exposure", "highlightcompr"),
    ("exposure", "shadowcompr"),
    ("coarse transformation", "rotate"),
    ("rotate", "degree"),
    ("common properties for transformations", "rotate"),
)

MAX_SIDECAR_BYTES = 2 * 1024 * 1024  # 2 MB safety cap


def find_rt_art_sidecar(image_path: str) -> tuple[Optional[str], str]:
    """Finds an existing `.pp3` (RawTherapee) or `.arp` (ART) sidecar for `image_path`.

    Checks `filename.ext.pp3`, `filename.ext.arp`, `filename.pp3`, `filename.arp`.
    Returns `(sidecar_path, editor)` where `editor` is `"rawtherapee"`, `"art"`, or `""`.
    """
    if not image_path or not isinstance(image_path, str):
        return None, ""
    norm = os.path.normpath(image_path)
    stem, _ext = os.path.splitext(norm)

    candidates = (
        (f"{norm}.pp3", "rawtherapee"),
        (f"{norm}.arp", "art"),
        (f"{stem}.pp3", "rawtherapee"),
        (f"{stem}.arp", "art"),
    )
    for cand, editor in candidates:
        if os.path.isfile(win_long_path(cand)):
            return cand, editor
    return None, ""


def _parse_ini_sections(raw_text: str) -> dict[str, dict[str, str]]:
    """Lightweight, crash-proof INI parser tolerant of RT/ART quirks (duplicate keys, no escaping)."""
    sections: dict[str, dict[str, str]] = {}
    current = ""
    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip().lower()
            sections.setdefault(current, {})
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            key = k.strip().lower()
            val = v.strip()
            if key:
                sections.setdefault(current, {})[key] = val
    return sections


def _parse_bool(val: Optional[str]) -> bool:
    return str(val or "").strip().lower() in ("true", "1", "yes")


def _parse_float(val: Optional[str]) -> Optional[float]:
    if val is None:
        return None
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return None


def _detect_develop_edits(sections: dict[str, dict[str, str]]) -> bool:
    for sec_name, kv in sections.items():
        if sec_name in _DEVELOP_ENABLED_SECTIONS and _parse_bool(kv.get("enabled")):
            return True

    for sec_name, key_name in _NONZERO_EDIT_KEYS:
        kv = sections.get(sec_name)
        if not kv or key_name not in kv:
            continue
        num = _parse_float(kv.get(key_name))
        if num is not None and abs(num) > 1e-4:
            return True

    # Detect non-default ToneCurve / Curve entries (e.g. `Curve=1;0;0;0.5;0.6;1;1;`)
    exp = sections.get("exposure") or {}
    for curve_key in ("curve", "curve2"):
        cval = str(exp.get(curve_key) or "").strip()
        if cval and cval not in ("0;", "0"):
            return True

    return False


def read_rt_art_sidecar(image_path: str) -> dict[str, Any]:
    """Reads a RawTherapee (`.pp3`) or ART (`.arp`) sidecar read-only for `image_path`.

    Returns a normalized dict:
        {
            "has_sidecar": bool,
            "editor": "rawtherapee" | "art" | "",
            "edit_source": "RawTherapee (.pp3)" | "ART (.arp)" | "",
            "sidecar_path": Optional[str],
            "edited": bool,
            "rating": Optional[int],   # -1 if InTrash, 1..5 if Rank > 0, else None
            "label": str,              # "", "Red", "Yellow", "Green", "Blue", "Purple"
            "in_trash": bool,
            "notes": str,
        }
    """
    empty: dict[str, Any] = {
        "has_sidecar": False,
        "editor": "",
        "edit_source": "",
        "sidecar_path": None,
        "edited": False,
        "rating": None,
        "label": "",
        "in_trash": False,
        "notes": "",
    }
    sc_path, editor = find_rt_art_sidecar(image_path)
    if not sc_path or not editor:
        return empty

    lp = win_long_path(sc_path)
    try:
        st = os.stat(lp)
        if st.st_size <= 0 or st.st_size > MAX_SIDECAR_BYTES:
            return {
                **empty,
                "has_sidecar": True,
                "editor": editor,
                "sidecar_path": sc_path,
            }
        with open(lp, "rb") as fh:
            raw_bytes = fh.read()
    except OSError as exc:
        logger.debug("Failed to read %s sidecar %s: %s", editor, sc_path, exc)
        return empty

    try:
        text = raw_bytes.decode("utf-8-sig", errors="replace")
    except Exception:
        return empty

    sections = _parse_ini_sections(text)
    gen = sections.get("general") or {}

    in_trash = _parse_bool(gen.get("intrash"))
    rating: Optional[int] = None
    if in_trash:
        rating = -1
    else:
        raw_rank = _parse_float(gen.get("rank"))
        if raw_rank is not None:
            r_int = int(round(raw_rank))
            if 1 <= r_int <= 5:
                rating = r_int

    label = ""
    raw_lbl = _parse_float(gen.get("colorlabel"))
    if raw_lbl is not None:
        label = _RT_COLOR_LABEL_MAP.get(int(round(raw_lbl)), "")

    notes = str(gen.get("notes") or "").strip()
    edited = _detect_develop_edits(sections)
    edit_source = (
        ("RawTherapee (.pp3)" if editor == "rawtherapee" else "ART (.arp)")
        if edited
        else ""
    )

    return {
        "has_sidecar": True,
        "editor": editor,
        "edit_source": edit_source,
        "sidecar_path": sc_path,
        "edited": edited,
        "rating": rating,
        "label": label,
        "in_trash": in_trash,
        "notes": notes,
    }


__all__ = [
    "MAX_SIDECAR_BYTES",
    "find_rt_art_sidecar",
    "read_rt_art_sidecar",
]
