"""Best-file ranking and soft/blurry image detection helpers for DupFinder Pro."""

import math
import os
from typing import Any, Optional

from backend.quality_utils import is_copy_like_filename

BLURRY_MIN_BEST_SHARPNESS = 50.0
BLURRY_RATIO_THRESHOLD = 0.40


def _audio_ranking_key(meta: dict[str, Any]) -> tuple[int, int, int, int, int, int, int]:
    protected = 1 if meta.get("is_protected") else 0
    lossless = 1 if meta.get("lossless") else 0
    bitrate = int(meta.get("bitrate") or 0)
    sample_rate = int(meta.get("sample_rate") or 0)
    size = int(meta.get("size") or 0)
    fname = meta.get("name") or os.path.basename(str(meta.get("path") or ""))
    is_copy = (
        bool(meta.get("is_copy_name"))
        if "is_copy_name" in meta
        else is_copy_like_filename(fname)
    )
    not_copy = 0 if is_copy else 1
    return (protected, lossless, bitrate, sample_rate, size, not_copy, -len(fname))


def _priority_person_metrics(meta: dict[str, Any]) -> tuple[bool, bool, float, str]:
    """Returns `(has_priority, priority_eyes_open, priority_eye_sharpness, primary_name)`.

    Evaluates blink and eye sharpness specifically on faces belonging to Priority Persons
    (`is_priority == True`), ignoring blinks by non-priority bystanders in the same frame.
    """
    raw_people = meta.get("people")
    if not isinstance(raw_people, list) or not raw_people:
        return False, False, 0.0, ""
    prio_entries = [p for p in raw_people if isinstance(p, dict) and bool(p.get("is_priority"))]
    if not prio_entries:
        return False, False, 0.0, ""

    primary_name = str(prio_entries[0].get("name") or "Priority Person").strip() or "Priority Person"
    faces = meta.get("faces") if isinstance(meta.get("faces"), list) else []
    matched_faces: list[dict[str, Any]] = []
    for pe in prio_entries:
        f_idx = pe.get("face_index")
        if isinstance(f_idx, int) and 0 <= f_idx < len(faces) and isinstance(faces[f_idx], dict):
            matched_faces.append(faces[f_idx])

    if matched_faces:
        eyes_open = not any(bool(f.get("eyes_closed")) for f in matched_faces)
        eye_sharp = max(float(f.get("eye_sharpness") or 0.0) for f in matched_faces)
        return True, eyes_open, eye_sharp, primary_name

    # Fallback when face_index list is unavailable on meta
    eyes_open = not bool(meta.get("any_eyes_closed"))
    eye_sharp = float(meta.get("primary_eye_sharpness") or 0.0)
    return True, eyes_open, eye_sharp, primary_name


def _media_ranking_key(
    meta: dict[str, Any],
    has_faces_in_set: bool,
    has_open_face: bool,
    has_priority_in_set: bool = False,
    has_open_priority: bool = False,
) -> tuple[
    int, int, int, int, int, int, int, int, int,
    int, float,
    int, float,
    float, int, int, int, int, float, int,
]:
    protected = 1 if meta.get("is_protected") else 0
    lr_pick_raw = int(meta.get("lr_pick") or 0)
    catalog_not_rejected = 0 if (bool(meta.get("catalog_rejected")) or lr_pick_raw == -1) else 1
    is_published = 1 if (meta.get("lr_published") or meta.get("is_published")) else 0
    lr_pick_pos = 1 if lr_pick_raw == 1 else 0
    lr_rating = int(meta.get("lr_rating") or 0)
    is_stack_leader = 1 if (meta.get("is_stack_leader") or meta.get("lr_stack_leader")) else 0
    lr_edited = 1 if meta.get("lr_edited") else 0
    lr_in_collections = 1 if int(meta.get("lr_collections") or 0) > 0 else 0
    lr_virtual_copy = 1 if meta.get("lr_virtual_copy") else 0

    # Priority-Person culling signals (evaluated above generic face ranking, below catalog)
    has_prio, prio_open, prio_sharp, _ = _priority_person_metrics(meta)
    if has_priority_in_set:
        prio_open_score = 1 if (has_prio and (prio_open or not has_open_priority)) else 0
        prio_sharp_score = prio_sharp if (has_prio and prio_sharp > 0.0) else 0.0
    else:
        prio_open_score = 0
        prio_sharp_score = 0.0

    face_count = int(meta.get("face_count") or 0)
    no_blink = 0 if (has_open_face and face_count > 0 and bool(meta.get("any_eyes_closed"))) else 1
    raw_eye_sharp = float(meta.get("primary_eye_sharpness") or 0.0)
    effective_eye_sharp = (
        raw_eye_sharp if (has_faces_in_set and face_count > 0 and raw_eye_sharp > 0.0) else 0.0
    )
    quality = float(meta.get("quality_score") or 0.0)
    res = meta.get("resolution")
    area = (res[0] * res[1]) if (isinstance(res, (tuple, list)) and len(res) == 2) else 0
    size = int(meta.get("size", 0))
    # Gentle expression/gaze tie-break when eyes are open (never overrides sharpness/quality/size/open-eyes/priority)
    gaze_expr_tiebreak = 0
    if has_faces_in_set and face_count > 0 and not bool(meta.get("any_eyes_closed")):
        if bool(meta.get("any_looking_at_camera")):
            gaze_expr_tiebreak += 1
        if bool(meta.get("any_mouth_open")) or bool(meta.get("any_looking_away")):
            gaze_expr_tiebreak -= 1
    fname = meta.get("name") or os.path.basename(str(meta.get("path") or ""))
    is_copy = (
        bool(meta.get("is_copy_name"))
        if "is_copy_name" in meta
        else is_copy_like_filename(fname)
    )
    not_copy = 0 if is_copy else 1
    mtime = float(meta.get("mtime", float("inf")))
    return (
        protected,
        catalog_not_rejected,
        is_published,
        lr_pick_pos,
        lr_rating,
        is_stack_leader,
        lr_edited,
        lr_in_collections,
        lr_virtual_copy,
        prio_open_score,
        prio_sharp_score,
        no_blink,
        effective_eye_sharp,
        quality,
        area,
        size,
        gaze_expr_tiebreak,
        not_copy,
        -mtime,
        -len(fname),
    )


def choose_best_index(metas: list[dict[str, Any]], mode: str) -> int:
    """Selects the index of the best file to keep in a duplicate set.

    In `audio` mode, prioritizes protected reference files ahead of lossless codecs,
    bitrate, sample rate, file size, and clean original filename. Otherwise prioritizes
    protected files, Lightroom Classic picks/ratings/edits/collections/virtual copies,
    `quality_score` (if available), resolution, file size, clean original filename
    (not a copy-like name), oldest mtime, and shorter filename.
    """
    if not metas:
        return 0
    if mode in ("keywords", "all_photos"):
        return 0
    if mode == "reverse":
        for idx, meta in enumerate(metas):
            if meta.get("is_query"):
                return idx
        return 0
    if mode == "audio":
        best_idx = 0
        best_key = (-1, -1, -1, -1, -1, -1, -10**9)
        for idx, meta in enumerate(metas):
            key = _audio_ranking_key(meta)
            if key > best_key:
                best_key = key
                best_idx = idx
        return best_idx

    has_faces_in_set = any(int(m.get("face_count") or 0) > 0 for m in metas)
    has_open_face = any(
        int(m.get("face_count") or 0) > 0 and not bool(m.get("any_eyes_closed"))
        for m in metas
    )
    prio_stats = [_priority_person_metrics(m) for m in metas]
    has_priority_in_set = any(p[0] for p in prio_stats)
    has_open_priority = any(p[0] and p[1] for p in prio_stats)

    media_keys: list[tuple] = []
    best_idx = 0
    best_key = (
        -1, -1, -1, -1, -1, -1, -1, -1, -1,
        -1, -1.0,
        -1, -1.0,
        -1.0, -1, -1, -10, -1, float("-inf"), -10**9,
    )
    for idx, meta in enumerate(metas):
        key = _media_ranking_key(
            meta,
            has_faces_in_set,
            has_open_face,
            has_priority_in_set=has_priority_in_set,
            has_open_priority=has_open_priority,
        )
        media_keys.append(key)
        if key > best_key:
            best_key = key
            best_idx = idx

    # Glass-Box Aesthetic Tie-Breaker (strictly downstream of protection, catalog,
    # priority person, open eyes, and sharpness/quality tier):
    # Only activates when two non-blink, non-blurry candidates share identical
    # top-tier flags (`key[:13]`), have `quality_score` within <= 3.0 points,
    # and the challenger leads `aesthetic_score` by >= 6.0 points.
    best_meta = metas[best_idx]
    best_aes = _parse_aesthetic(best_meta)
    if (
        best_aes is not None
        and not bool(best_meta.get("any_eyes_closed"))
        and not bool(best_meta.get("is_blurry"))
    ):
        best_tier = media_keys[best_idx][:13]
        best_q = float(media_keys[best_idx][13])
        chosen_idx = best_idx
        chosen_aes = best_aes
        for idx, meta in enumerate(metas):
            if idx == best_idx:
                continue
            if media_keys[idx][:13] != best_tier:
                continue
            if bool(meta.get("any_eyes_closed")) or bool(meta.get("is_blurry")):
                continue
            cand_q = float(media_keys[idx][13])
            if abs(best_q - cand_q) > 3.0:
                continue
            cand_aes = _parse_aesthetic(meta)
            if cand_aes is None:
                continue
            if cand_aes - best_aes >= 6.0 and cand_aes > chosen_aes:
                chosen_idx = idx
                chosen_aes = cand_aes
        best_idx = chosen_idx

    return best_idx


def _parse_aesthetic(meta: dict[str, Any]) -> Optional[float]:
    raw = meta.get("aesthetic_score")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val):
            return max(0.0, min(100.0, val))
    return None


def explain_best_reason(metas: list[dict[str, Any]], best_idx: int, mode: str) -> str:
    """Returns a concise human-readable reason why `metas[best_idx]` beat the runner-up."""
    if not metas or len(metas) < 2 or mode in ("keywords", "all_photos"):
        return ""
    if not (0 <= best_idx < len(metas)):
        return ""
    if mode == "reverse":
        return "Reference Query Image"

    if mode == "audio":
        audio_keys = [_audio_ranking_key(m) for m in metas]
        runner_idx = max(
            (i for i in range(len(metas)) if i != best_idx),
            key=lambda i: audio_keys[i],
        )
        bk = audio_keys[best_idx]
        rk = audio_keys[runner_idx]
        audio_labels = (
            "Protected reference folder",
            "Won on: Lossless Audio",
            "Won on: Higher Bitrate",
            "Won on: Higher Sample Rate",
            "Won on: Larger File Size",
            "Won on: Clean Original Filename",
            "Won on: Shorter Filename",
        )
        for idx, label in enumerate(audio_labels):
            if bk[idx] > rk[idx]:
                return label
        return ""

    has_faces_in_set = any(int(m.get("face_count") or 0) > 0 for m in metas)
    has_open_face = any(
        int(m.get("face_count") or 0) > 0 and not bool(m.get("any_eyes_closed"))
        for m in metas
    )
    prio_stats = [_priority_person_metrics(m) for m in metas]
    has_priority_in_set = any(p[0] for p in prio_stats)
    has_open_priority = any(p[0] and p[1] for p in prio_stats)
    media_keys = [
        _media_ranking_key(
            m,
            has_faces_in_set,
            has_open_face,
            has_priority_in_set=has_priority_in_set,
            has_open_priority=has_open_priority,
        )
        for m in metas
    ]
    runner_idx = max(
        (i for i in range(len(metas)) if i != best_idx),
        key=lambda i: media_keys[i],
    )
    bk = media_keys[best_idx]
    rk = media_keys[runner_idx]
    best_meta = metas[best_idx]
    runner_meta = metas[runner_idx]
    _, _, _, prio_name = prio_stats[best_idx]

    best_aes = _parse_aesthetic(best_meta)
    runner_aes = _parse_aesthetic(runner_meta)
    aes_note = ""
    if best_aes is not None and runner_aes is not None and (best_aes - runner_aes) >= 6.0:
        aes_note = f"Aesthetic: {round(best_aes)} vs {round(runner_aes)}"

    def _with_aes(reason: str) -> str:
        return f"{reason} · {aes_note}" if (reason and aes_note) else (reason or aes_note)

    if bk[0] > rk[0]:
        return _with_aes("Protected reference folder")
    if bk[1] > rk[1]:
        return _with_aes("Won on: Not Rejected in Catalog")
    if bk[2] > rk[2]:
        return _with_aes("Won on: Published in Lightroom")
    if bk[3] > rk[3]:
        return _with_aes("Won on: Catalog Pick Flag")
    if bk[4] > rk[4]:
        return _with_aes(f"Won on: Catalog Rating ({bk[4]}★ vs {rk[4]}★)")
    if bk[5] > rk[5]:
        return _with_aes("Won on: Stack / Group Leader")
    if bk[6] > rk[6]:
        return _with_aes("Won on: Edited in Catalog")
    if bk[7] > rk[7]:
        return _with_aes("Won on: In Catalog Collections")
    if bk[8] > rk[8]:
        return _with_aes("Won on: Virtual Copy")
    if bk[9] > rk[9]:
        return _with_aes(f"Priority Person ({prio_name}): Eyes Open")
    if bk[10] > rk[10]:
        return _with_aes(f"Priority Person ({prio_name}): Eye Sharpness {round(bk[10])} vs {round(rk[10])}")
    if bk[11] > rk[11]:
        return _with_aes("Won on: Eyes Open (runner-up blinked)")
    if bk[12] > rk[12]:
        return _with_aes(f"Won on: Eye Sharpness ({round(bk[12])} vs {round(rk[12])})")
    if bk[:13] == rk[:13] and abs(bk[13] - rk[13]) <= 3.0 and aes_note:
        return f"Won on: {aes_note}"
    if bk[13] > rk[13]:
        return _with_aes(f"Won on: Quality Score (Q{round(bk[13])} vs Q{round(rk[13])})")
    if bk[14] > rk[14]:
        b_res = best_meta.get("resolution")
        r_res = runner_meta.get("resolution")
        if (
            isinstance(b_res, (tuple, list))
            and len(b_res) == 2
            and isinstance(r_res, (tuple, list))
            and len(r_res) == 2
        ):
            return _with_aes(f"Won on: Higher Resolution ({int(b_res[0])}×{int(b_res[1])} vs {int(r_res[0])}×{int(r_res[1])})")
        return _with_aes("Won on: Higher Resolution")
    if bk[15] > rk[15]:
        return _with_aes("Won on: Larger File Size")
    if bk[16] > rk[16]:
        return _with_aes("Won on: Eye Contact / Expression")
    if bk[17] > rk[17]:
        return _with_aes("Won on: Clean Original Filename")
    if bk[18] > rk[18]:
        return _with_aes("Won on: Oldest Original Timestamp")
    if bk[19] > rk[19]:
        return _with_aes("Won on: Shorter Filename")
    return f"Won on: {aes_note}" if aes_note else ""


def flag_blurry_metas(
    metas: list[dict[str, Any]],
    best_idx: int,
    min_best_sharpness: float = BLURRY_MIN_BEST_SHARPNESS,
    ratio_threshold: float = BLURRY_RATIO_THRESHOLD,
) -> list[bool]:
    """Returns a per-item boolean list flagging significantly softer/blurry shots.

    A non-best item is flagged blurry when the set's reference sharpness is at least
    `min_best_sharpness` and the item's positive sharpness falls below
    `best_sharpness * ratio_threshold`. When portrait eye-sharpness metrics are
    present on the best frame, `primary_eye_sharpness` is used as the reference
    and comparison metric (with fallback to full-frame `sharpness` for non-face items).
    """
    if not metas:
        return []

    best_eye_sharp = (
        float(metas[best_idx].get("primary_eye_sharpness") or 0.0)
        if 0 <= best_idx < len(metas)
        else 0.0
    )
    use_eye_sharp = best_eye_sharp > 0.0

    if use_eye_sharp:
        best_sharpness = best_eye_sharp
    else:
        best_sharp_val = (
            float(metas[best_idx].get("sharpness") or 0.0)
            if 0 <= best_idx < len(metas)
            else 0.0
        )
        max_sharp_val = max((float(m.get("sharpness") or 0.0) for m in metas), default=0.0)
        best_sharpness = best_sharp_val if best_sharp_val > 0.0 else max_sharp_val

    cutoff = best_sharpness * ratio_threshold

    flags: list[bool] = []
    for idx, meta in enumerate(metas):
        is_best = (idx == best_idx) or bool(meta.get("is_query"))
        if use_eye_sharp and int(meta.get("face_count") or 0) > 0:
            eye_s = float(meta.get("primary_eye_sharpness") or 0.0)
            file_sharpness = eye_s if eye_s > 0.0 else float(meta.get("sharpness") or 0.0)
        else:
            file_sharpness = float(meta.get("sharpness") or 0.0)
        flags.append(
            bool(
                not is_best
                and best_sharpness >= min_best_sharpness
                and 0.0 < file_sharpness < cutoff
            )
        )
    return flags


def flag_blink_metas(metas: list[dict[str, Any]], best_idx: int) -> list[bool]:
    """Returns a per-item boolean list flagging non-best portrait shots with closed eyes.

    Only flags blinks when at least one other photo in the set has a detected face
    with open eyes (so sleeping-portrait series are not penalized).
    """
    if not metas:
        return []

    has_open_face = any(
        int(m.get("face_count") or 0) > 0 and not bool(m.get("any_eyes_closed"))
        for m in metas
    )
    if not has_open_face:
        return [False] * len(metas)

    flags: list[bool] = []
    for idx, meta in enumerate(metas):
        is_best = (idx == best_idx) or bool(meta.get("is_query"))
        face_count = int(meta.get("face_count") or 0)
        any_closed = bool(meta.get("any_eyes_closed"))
        flags.append(bool(not is_best and face_count > 0 and any_closed))
    return flags


def flag_eye_focus_metas(metas: list[dict[str, Any]], best_idx: int) -> list[bool]:
    """Marks the single open-eyed portrait with the highest `primary_eye_sharpness > 0` as `is_eye_focus`."""
    if not metas:
        return []

    top_idx: int = -1
    top_sharp: float = 0.0
    for idx, meta in enumerate(metas):
        if int(meta.get("face_count") or 0) <= 0:
            continue
        if bool(meta.get("any_eyes_closed")):
            continue
        eye_sharp = float(meta.get("primary_eye_sharpness") or 0.0)
        if eye_sharp <= 0.0:
            continue
        if eye_sharp > top_sharp or (eye_sharp == top_sharp and idx == best_idx):
            top_sharp = eye_sharp
            top_idx = idx

    return [idx == top_idx for idx in range(len(metas))]


__all__ = [
    "BLURRY_MIN_BEST_SHARPNESS",
    "BLURRY_RATIO_THRESHOLD",
    "choose_best_index",
    "explain_best_reason",
    "flag_blink_metas",
    "flag_blurry_metas",
    "flag_eye_focus_metas",
]
