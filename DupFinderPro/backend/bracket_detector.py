"""Pure-Python EXIF Bracketing & Shooting-Sequence Detector (v9.17.0).

Detects multi-frame computational photography sets from ordered EXIF/library metadata:
- **HDR / Exposure Bracketing (AEB):** rapid sequence (<= 5s gap), same camera & focal length,
  exposure span >= 0.65 EV across >= 3 frames (or >= 2 frames when EXIF ExposureMode == 2).
- **Focus Stacking / Focus Bracketing:** rapid burst (<= 3s gap, >= 3 frames), locked exposure
  (<= 0.30 EV spread), shifting SubjectDistance / focus position across >= 3 distinct levels.
- **Panorama Sweeps:** consecutive frames (>= 3 frames, <= 8s gap), same camera & focal length,
  locked/manual exposure (<= 0.35 EV spread) with panning cadence or moderate overlap similarity.

Invariants:
- Zero external dependencies beyond Python stdlib + project `open_image_header_safe()`.
- 100% read-only; never modifies original media or catalog files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import logging
import math
import os
import re
from typing import Any, Optional

from utils.image_io import open_image_header_safe

logger = logging.getLogger(__name__)

# Standard EXIF tag IDs
_TAG_MAKE = 271
_TAG_MODEL = 272
_TAG_DATETIME = 306
_TAG_EXIF_IFD = 0x8769
_TAG_EXPOSURE_TIME = 33434
_TAG_FNUMBER = 33437
_TAG_ISO = 34855
_TAG_DATETIME_ORIGINAL = 36867
_TAG_EXPOSURE_BIAS = 37380
_TAG_SUBJECT_DISTANCE = 37382
_TAG_FOCAL_LENGTH = 37386
_TAG_EXPOSURE_MODE = 41986  # 0=Auto, 1=Manual, 2=AutoBracket
_TAG_WHITE_BALANCE = 41987  # 0=Auto, 1=Manual

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?"
)

BRACKET_LABELS: dict[str, str] = {
    "hdr": "HDR",
    "focus_stack": "Focus Stack",
    "pano": "Pano",
}


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, tuple) and len(val) == 2:
        try:
            num = float(val[0])
            den = float(val[1])
            if den != 0.0:
                f = num / den
                return f if math.isfinite(f) else None
        except (TypeError, ValueError):
            return None
    try:
        # Handle Pillow IFDRational or numeric strings like "1/250"
        if isinstance(val, str) and "/" in val:
            parts = val.strip().split("/", 1)
            den = float(parts[1])
            if den != 0.0:
                f = float(parts[0]) / den
                return f if math.isfinite(f) else None
            return None
        f = float(val)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def _parse_exif_ts(raw_val: Any) -> Optional[float]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        f = float(raw_val)
        return f if math.isfinite(f) and f > 0.0 else None
    text = str(raw_val).strip("\x00 ").strip()
    if not text or text.startswith("0000:00:00"):
        return None
    m = _EXIF_DT_RE.match(text)
    if not m:
        return None
    try:
        yr, mo, dy, hh, mm, ss = (int(m.group(i)) for i in range(1, 7))
        frac = float(f"0.{m.group(7)}") if m.group(7) else 0.0
        dt = datetime(yr, mo, dy, hh, mm, ss, tzinfo=timezone.utc)
        return float(dt.timestamp()) + frac
    except ValueError:
        return None


def compute_ev(
    aperture: Optional[float],
    shutter_s: Optional[float],
    iso: Optional[float],
) -> Optional[float]:
    """Computes Exposure Value normalized to ISO 100: `log2(N^2 / t) - log2(ISO / 100)`.

    Higher EV = darker exposure (faster shutter / smaller aperture / lower ISO).
    Lower EV = brighter exposure (slower shutter / wider aperture / higher ISO).
    """
    n = _to_float(aperture)
    t = _to_float(shutter_s)
    s = _to_float(iso)
    if n is None or t is None or n <= 0.0 or t <= 0.0:
        return None
    iso_val = s if (s is not None and s > 0.0) else 100.0
    try:
        ev100 = math.log2((n * n) / t) - math.log2(iso_val / 100.0)
        return round(ev100, 3) if math.isfinite(ev100) else None
    except ValueError:
        return None


def extract_bracket_exif(image_path: str) -> dict[str, Any]:
    """Extracts bracketing-relevant EXIF fields using header-only safe reading."""
    info: dict[str, Any] = {
        "camera_model": "",
        "focal_mm": None,
        "aperture": None,
        "shutter_s": None,
        "iso": None,
        "ev": None,
        "exposure_bias": None,
        "exposure_mode": None,
        "subject_distance": None,
        "wb_mode": None,
        "exif_ts": None,
        "width": None,
        "height": None,
    }
    if not image_path or not os.path.isfile(image_path):
        return info

    try:
        with open_image_header_safe(image_path) as img:
            w, h = img.size
            info["width"] = int(w) if w else None
            info["height"] = int(h) if h else None
            exif = img.getexif()
            if not exif:
                return info

            make = str(exif.get(_TAG_MAKE) or "").strip()
            model = str(exif.get(_TAG_MODEL) or "").strip()
            info["camera_model"] = model or make

            exif_ifd = {}
            try:
                if hasattr(exif, "get_ifd"):
                    exif_ifd = exif.get_ifd(_TAG_EXIF_IFD) or {}
            except Exception:
                exif_ifd = {}

            def _get(tag_id: int) -> Any:
                val = exif_ifd.get(tag_id)
                if val is None:
                    val = exif.get(tag_id)
                return val

            info["exif_ts"] = _parse_exif_ts(
                _get(_TAG_DATETIME_ORIGINAL) or _get(_TAG_DATETIME)
            )
            info["shutter_s"] = _to_float(_get(_TAG_EXPOSURE_TIME))
            info["aperture"] = _to_float(_get(_TAG_FNUMBER))
            raw_iso = _get(_TAG_ISO)
            if isinstance(raw_iso, (list, tuple)) and raw_iso:
                raw_iso = raw_iso[0]
            info["iso"] = _to_float(raw_iso)
            info["focal_mm"] = _to_float(_get(_TAG_FOCAL_LENGTH))
            info["exposure_bias"] = _to_float(_get(_TAG_EXPOSURE_BIAS))

            raw_em = _get(_TAG_EXPOSURE_MODE)
            if raw_em is not None:
                em_f = _to_float(raw_em)
                if em_f is not None:
                    info["exposure_mode"] = int(round(em_f))

            raw_wb = _get(_TAG_WHITE_BALANCE)
            if raw_wb is not None:
                wb_f = _to_float(raw_wb)
                if wb_f is not None:
                    info["wb_mode"] = int(round(wb_f))

            dist = _to_float(_get(_TAG_SUBJECT_DISTANCE))
            if dist is not None and dist > 0.0 and dist < 1e6:
                info["subject_distance"] = round(dist, 4)

            info["ev"] = compute_ev(info["aperture"], info["shutter_s"], info["iso"])
    except Exception as exc:
        logger.debug("Header EXIF bracket read skipped for %s: %s", image_path, exc)

    return info


@dataclass
class _FrameRecord:
    path: str
    dir_key: str
    camera_key: str
    exif_ts: float
    focal_mm: Optional[float]
    aperture: Optional[float]
    shutter_s: Optional[float]
    iso: Optional[float]
    ev: Optional[float]
    exposure_bias: Optional[float]
    exposure_mode: Optional[int]
    subject_distance: Optional[float]
    wb_mode: Optional[int]
    orientation: str  # "L", "P", or ""
    visual_sim_prev: Optional[float] = None
    focus_position: Optional[float] = None


@dataclass
class BracketSet:
    set_id: str
    kind: str  # "hdr" | "focus_stack" | "pano"
    label: str
    paths: list[str]
    frame_count: int
    confidence: float
    reason: str
    ev_span: Optional[float] = None
    ev_steps: list[float] = field(default_factory=list)
    distance_span_m: Optional[float] = None
    focal_mm: Optional[float] = None
    duration_sec: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "set_id": self.set_id,
            "kind": self.kind,
            "label": self.label,
            "paths": list(self.paths),
            "frame_count": self.frame_count,
            "confidence": round(self.confidence, 3),
            "reason": self.reason,
            "ev_span": round(self.ev_span, 2) if self.ev_span is not None else None,
            "ev_steps": [round(v, 2) for v in self.ev_steps],
            "distance_span_m": (
                round(self.distance_span_m, 4) if self.distance_span_m is not None else None
            ),
            "focal_mm": round(self.focal_mm, 1) if self.focal_mm is not None else None,
            "duration_sec": round(self.duration_sec, 2),
        }


def _normalize_frame(item: dict[str, Any], enrich_exif: bool) -> Optional[_FrameRecord]:
    raw_path = item.get("canonical_path") or item.get("path") or ""
    path = str(raw_path).strip()
    if not path:
        return None

    camera = str(item.get("camera_model") or item.get("camera") or "").strip()
    focal_mm = _to_float(item.get("focal_mm"))
    if focal_mm is None:
        focal_mm = _to_float(item.get("focal_35mm"))
    aperture = _to_float(item.get("aperture"))
    shutter_s = _to_float(item.get("shutter_s"))
    if shutter_s is None:
        shutter_s = _to_float(item.get("exposure_time_sec"))
    iso = _to_float(item.get("iso"))
    exposure_bias = _to_float(item.get("exposure_bias"))
    raw_em = item.get("exposure_mode")
    exposure_mode = int(round(float(raw_em))) if _to_float(raw_em) is not None else None
    raw_wb = item.get("wb_mode")
    wb_mode = int(round(float(raw_wb))) if _to_float(raw_wb) is not None else None
    subject_distance = _to_float(item.get("subject_distance"))
    focus_position = _to_float(item.get("focus_position"))
    visual_sim_prev = _to_float(item.get("visual_sim_prev"))

    exif_ts = _parse_exif_ts(item.get("exif_ts"))
    w = _to_float(item.get("width"))
    h = _to_float(item.get("height"))

    if enrich_exif and (
        exif_ts is None
        or exposure_bias is None
        or exposure_mode is None
        or subject_distance is None
    ):
        ex = extract_bracket_exif(path)
        if not camera and ex["camera_model"]:
            camera = ex["camera_model"]
        if focal_mm is None:
            focal_mm = ex["focal_mm"]
        if aperture is None:
            aperture = ex["aperture"]
        if shutter_s is None:
            shutter_s = ex["shutter_s"]
        if iso is None:
            iso = ex["iso"]
        if exposure_bias is None:
            exposure_bias = ex["exposure_bias"]
        if exposure_mode is None:
            exposure_mode = ex["exposure_mode"]
        if wb_mode is None:
            wb_mode = ex["wb_mode"]
        if subject_distance is None:
            subject_distance = ex["subject_distance"]
        if exif_ts is None:
            exif_ts = ex["exif_ts"]
        if w is None:
            w = ex["width"]
        if h is None:
            h = ex["height"]

    if exif_ts is None:
        return None

    ev = _to_float(item.get("ev"))
    if ev is None:
        ev = compute_ev(aperture, shutter_s, iso)

    orientation = ""
    if w and h and w > 0 and h > 0:
        if w > h * 1.05:
            orientation = "L"
        elif h > w * 1.05:
            orientation = "P"
        else:
            orientation = "S"

    dir_key = os.path.normcase(os.path.dirname(os.path.normpath(path)))
    camera_key = camera.lower().strip()

    return _FrameRecord(
        path=path,
        dir_key=dir_key,
        camera_key=camera_key,
        exif_ts=exif_ts,
        focal_mm=focal_mm,
        aperture=aperture,
        shutter_s=shutter_s,
        iso=iso,
        ev=ev,
        exposure_bias=exposure_bias,
        exposure_mode=exposure_mode,
        subject_distance=subject_distance,
        wb_mode=wb_mode,
        orientation=orientation,
        visual_sim_prev=visual_sim_prev,
        focus_position=focus_position,
    )


def _focal_compatible(f1: Optional[float], f2: Optional[float]) -> bool:
    if f1 is None or f2 is None:
        return True
    tol = max(2.0, 0.08 * max(f1, f2))
    return abs(f1 - f2) <= tol


def _frame_ev_metric(fr: _FrameRecord) -> Optional[float]:
    if fr.ev is not None:
        return fr.ev
    if fr.exposure_bias is not None:
        return -fr.exposure_bias
    return None


def _exposure_locked(frames: list[_FrameRecord], max_ev_spread: float) -> bool:
    evs = [v for v in (_frame_ev_metric(f) for f in frames) if v is not None]
    if len(evs) >= 2:
        if (max(evs) - min(evs)) > max_ev_spread:
            return False
        return True
    # Fallback: compare raw shutter/aperture/iso directly if EV unavailable
    sh = {round(f.shutter_s, 6) for f in frames if f.shutter_s is not None}
    ap = {round(f.aperture, 2) for f in frames if f.aperture is not None}
    isos = {int(round(f.iso)) for f in frames if f.iso is not None}
    if not sh and not ap and not isos:
        return False
    return len(sh) <= 1 and len(ap) <= 1 and len(isos) <= 1


def _try_classify_hdr(
    frames: list[_FrameRecord],
    *,
    min_ev_span: float,
    set_idx: int,
) -> Optional[BracketSet]:
    has_aeb_flag = any(f.exposure_mode == 2 for f in frames)
    min_frames = 2 if has_aeb_flag else 3
    if len(frames) < min_frames:
        return None

    # Prefer explicit exposure_bias when all frames have it and it varies; else computed EV
    biases = [f.exposure_bias for f in frames if f.exposure_bias is not None]
    evs = [f.ev for f in frames if f.ev is not None]

    values: list[float] = []
    if len(evs) == len(frames):
        # Convert EV100 into relative brightness deltas centered on median
        med = sorted(evs)[len(evs) // 2]
        values = [round(med - v, 2) for v in evs]
    elif len(biases) == len(frames):
        values = [round(v, 2) for v in biases]
    else:
        return None

    span = max(values) - min(values)
    if span < min_ev_span or span > 14.0:
        return None

    distinct_steps = sorted({round(v, 1) for v in values})
    if len(distinct_steps) < 2:
        return None

    # Reject long bursts where almost all shots share the exact same exposure (e.g., 10 normal shots + 1 outlier)
    if len(frames) >= 4 and len(distinct_steps) == 2:
        counts_by_step = {
            s: sum(1 for v in values if abs(round(v, 1) - s) < 1e-6)
            for s in distinct_steps
        }
        if min(counts_by_step.values()) == 1 and max(counts_by_step.values()) >= len(frames) - 1:
            return None

    conf = 0.72
    if has_aeb_flag:
        conf += 0.18
    if len(distinct_steps) >= 3:
        conf += 0.10
    if len(frames) in (3, 5, 7):
        conf += 0.05
    conf = min(0.99, conf)

    step_str = " / ".join(f"{v:+.1f}" for v in distinct_steps[:5])
    duration = max(0.0, frames[-1].exif_ts - frames[0].exif_ts)
    focal = frames[0].focal_mm
    reason = f"HDR / AEB · {len(frames)} frames · {span:.1f} EV span ({step_str} EV)"
    return BracketSet(
        set_id=f"hdr_{set_idx:04d}",
        kind="hdr",
        label=BRACKET_LABELS["hdr"],
        paths=[f.path for f in frames],
        frame_count=len(frames),
        confidence=conf,
        reason=reason,
        ev_span=span,
        ev_steps=distinct_steps,
        focal_mm=focal,
        duration_sec=duration,
    )


def _try_classify_focus_stack(
    frames: list[_FrameRecord],
    *,
    set_idx: int,
) -> Optional[BracketSet]:
    if len(frames) < 3:
        return None
    if not _exposure_locked(frames, max_ev_spread=0.30):
        return None

    dists = [f.subject_distance for f in frames if f.subject_distance is not None and f.subject_distance > 0]
    fpos = [f.focus_position for f in frames if f.focus_position is not None]

    dist_span: Optional[float] = None
    conf = 0.0
    if len(dists) >= 3:
        distinct_d = {round(d, 4) for d in dists}
        if len(distinct_d) >= 3:
            dist_span = max(dists) - min(dists)
            # Check monotonicity (focus sweeps usually move near->far or far->near)
            inc = sum(1 for i in range(1, len(dists)) if dists[i] > dists[i - 1])
            dec = sum(1 for i in range(1, len(dists)) if dists[i] < dists[i - 1])
            mono_ratio = max(inc, dec) / max(1, len(dists) - 1)
            if mono_ratio >= 0.65:
                conf = min(0.97, 0.78 + 0.15 * mono_ratio)
    elif len(fpos) >= 3:
        distinct_p = {round(p, 3) for p in fpos}
        if len(distinct_p) >= 3:
            inc = sum(1 for i in range(1, len(fpos)) if fpos[i] > fpos[i - 1])
            dec = sum(1 for i in range(1, len(fpos)) if fpos[i] < fpos[i - 1])
            mono_ratio = max(inc, dec) / max(1, len(fpos) - 1)
            if mono_ratio >= 0.65:
                conf = min(0.95, 0.74 + 0.15 * mono_ratio)

    if conf <= 0.0:
        return None

    duration = max(0.0, frames[-1].exif_ts - frames[0].exif_ts)
    dist_note = f" · Δ{dist_span:.2f}m focus sweep" if dist_span is not None else ""
    reason = f"Focus Stack · {len(frames)} frames · locked exposure{dist_note}"
    return BracketSet(
        set_id=f"focus_{set_idx:04d}",
        kind="focus_stack",
        label=BRACKET_LABELS["focus_stack"],
        paths=[f.path for f in frames],
        frame_count=len(frames),
        confidence=conf,
        reason=reason,
        distance_span_m=dist_span,
        focal_mm=frames[0].focal_mm,
        duration_sec=duration,
    )


def _try_classify_pano(
    frames: list[_FrameRecord],
    *,
    set_idx: int,
) -> Optional[BracketSet]:
    if len(frames) < 3:
        return None
    if not _exposure_locked(frames, max_ev_spread=0.35):
        return None

    sims = [f.visual_sim_prev for f in frames[1:] if f.visual_sim_prev is not None]
    manual_exp = all(f.exposure_mode == 1 for f in frames)
    manual_wb = all(f.wb_mode == 1 for f in frames)
    gaps = [frames[i].exif_ts - frames[i - 1].exif_ts for i in range(1, len(frames))]
    median_gap = sorted(gaps)[len(gaps) // 2] if gaps else 0.0

    conf = 0.0
    if sims:
        med_sim = sorted(sims)[len(sims) // 2]
        # Panorama sweeps overlap partially (0.20..0.88), unlike near-identical bursts (> 0.92)
        if 0.20 <= med_sim <= 0.88:
            conf = 0.74
            if manual_exp:
                conf += 0.14
            if manual_wb:
                conf += 0.06
    else:
        # Without visual similarity cues, require explicit manual exposure/WB + panning cadence (>= 0.4s)
        if (manual_exp or manual_wb) and median_gap >= 0.4:
            conf = 0.70 + (0.12 if manual_exp else 0.0) + (0.06 if manual_wb else 0.0)

    if conf <= 0.0:
        return None

    conf = min(0.95, conf)
    duration = max(0.0, frames[-1].exif_ts - frames[0].exif_ts)
    focal = frames[0].focal_mm
    focal_str = f" · {int(round(focal))}mm" if focal is not None else ""
    reason = f"Panorama Sweep · {len(frames)} frames{focal_str} · locked exposure"
    return BracketSet(
        set_id=f"pano_{set_idx:04d}",
        kind="pano",
        label=BRACKET_LABELS["pano"],
        paths=[f.path for f in frames],
        frame_count=len(frames),
        confidence=conf,
        reason=reason,
        focal_mm=focal,
        duration_sec=duration,
    )


def _split_runs(
    frames: list[_FrameRecord],
    max_gap_sec: float,
) -> list[list[_FrameRecord]]:
    if not frames:
        return []
    runs: list[list[_FrameRecord]] = [[frames[0]]]
    for fr in frames[1:]:
        prev = runs[-1][-1]
        same_context = (
            fr.dir_key == prev.dir_key
            and fr.camera_key == prev.camera_key
            and (not fr.orientation or not prev.orientation or fr.orientation == prev.orientation)
            and _focal_compatible(fr.focal_mm, prev.focal_mm)
            and 0.0 <= (fr.exif_ts - prev.exif_ts) <= max_gap_sec
        )
        if same_context:
            runs[-1].append(fr)
        else:
            runs.append([fr])
    return runs


def detect_bracket_sets(
    items: list[dict[str, Any]],
    *,
    hdr_max_gap_sec: float = 5.0,
    focus_max_gap_sec: float = 3.0,
    pano_max_gap_sec: float = 8.0,
    min_hdr_ev_span: float = 0.65,
    enrich_exif: bool = False,
) -> dict[str, Any]:
    """Detects HDR/AEB, Focus-Stack, and Panorama Sweep sets across `items`.

    Returns:
        {
            "sets": [BracketSet.to_dict(), ...],
            "by_path": { path: { set_id, kind, label, frame_count, index, ev_span, confidence, reason } },
            "counts": { "hdr": int, "focus_stack": int, "pano": int, "total_sets": int, "total_frames": int },
        }
    """
    records: list[_FrameRecord] = []
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        rec = _normalize_frame(raw, enrich_exif=enrich_exif)
        if rec is not None:
            records.append(rec)

    records.sort(key=lambda r: (r.dir_key, r.camera_key, r.exif_ts, r.path))

    detected: list[BracketSet] = []
    claimed_paths: set[str] = set()
    counters = {"hdr": 0, "focus_stack": 0, "pano": 0}

    # Pass 1: HDR / Exposure Bracketing (highest priority)
    for run in _split_runs(records, max_gap_sec=max(0.5, float(hdr_max_gap_sec))):
        cand = _try_classify_hdr(
            run,
            min_ev_span=float(min_hdr_ev_span),
            set_idx=counters["hdr"] + 1,
        )
        if cand is not None:
            counters["hdr"] += 1
            detected.append(cand)
            claimed_paths.update(cand.paths)

    # Pass 2: Focus Stacking on unclaimed frames
    remaining_for_focus = [r for r in records if r.path not in claimed_paths]
    for run in _split_runs(remaining_for_focus, max_gap_sec=max(0.5, float(focus_max_gap_sec))):
        cand = _try_classify_focus_stack(run, set_idx=counters["focus_stack"] + 1)
        if cand is not None:
            counters["focus_stack"] += 1
            detected.append(cand)
            claimed_paths.update(cand.paths)

    # Pass 3: Panorama Sweeps on remaining unclaimed frames
    remaining_for_pano = [r for r in records if r.path not in claimed_paths]
    for run in _split_runs(remaining_for_pano, max_gap_sec=max(0.5, float(pano_max_gap_sec))):
        cand = _try_classify_pano(run, set_idx=counters["pano"] + 1)
        if cand is not None:
            counters["pano"] += 1
            detected.append(cand)
            claimed_paths.update(cand.paths)

    sets_dicts = [s.to_dict() for s in detected]
    by_path: dict[str, dict[str, Any]] = {}
    total_frames = 0
    for s in detected:
        total_frames += s.frame_count
        for idx, p in enumerate(s.paths, start=1):
            by_path[p] = {
                "set_id": s.set_id,
                "kind": s.kind,
                "label": s.label,
                "frame_count": s.frame_count,
                "index": idx,
                "ev_span": round(s.ev_span, 2) if s.ev_span is not None else None,
                "confidence": round(s.confidence, 3),
                "reason": s.reason,
            }

    return {
        "sets": sets_dicts,
        "by_path": by_path,
        "counts": {
            "hdr": counters["hdr"],
            "focus_stack": counters["focus_stack"],
            "pano": counters["pano"],
            "total_sets": len(detected),
            "total_frames": total_frames,
        },
    }


__all__ = [
    "BRACKET_LABELS",
    "BracketSet",
    "compute_ev",
    "detect_bracket_sets",
    "extract_bracket_exif",
]
