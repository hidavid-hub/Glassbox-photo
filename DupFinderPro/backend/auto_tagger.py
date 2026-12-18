"""Zero-Clutter Auto-Tagging Engine for DupFinder Pro v8.7.0.

Combines:
1. Pre-encoded CLIP ViT-B/32 curated tag matrix (cached as `.npy` keyed by `tag_bank_hash()`),
   evaluated in < 1 ms per photo via `image_vec @ tag_matrix.T`.
2. Deterministic 0-hallucination tags from `HashCache` (`face:v1`), EXIF optics/exposure/flash,
   64x64 thumbnail chrominance (`black-and-white`), and optional EXIF season.
3. Strict Two-Tier Budget (`auto_tags` with per-category caps + `suggested_tags` for 1-click
   acceptance) with Zero-Tag Fallback (never guesses when confidence is below threshold).

Invariants:
- Strictly read-only on original media files.
- Uses `win_long_path()` for file I/O and unprefixed paths for `HashCache` keys.
"""

from __future__ import annotations

import gc
import json
import logging
import os
import re
import threading
import uuid
from typing import Any, Callable, Optional

import numpy as np
from PIL import Image

from backend.ai_embeddings import AIEmbeddingEngine
from backend.face_culling import FACE_CACHE_ALGO
from backend.geo_tagger import reverse_geocode
from backend.hashing_utils import get_hash_cache
from backend.quality_utils import _extract_gps_from_img
from backend.tag_bank import (
    CATEGORY_CAPS,
    DETERMINISTIC_TAG_LABELS,
    TAG_BANK,
    format_hierarchical_tag,
    get_tag_label,
    tag_bank_hash,
)
from backend.text_search import (
    ClipTextEncoder,
    calibrate_siglip2_score,
    get_text_encoder,
    is_text_search_ready,
    release_text_encoder,
)
from backend.xmp_writer import normalize_xmp_naming, read_xmp_tags
from config import APP_DIR, MODELS_DIR, SUPPORTED_IMAGE_EXTENSIONS
from utils.helpers import win_long_path
from utils.image_io import is_raw_path, open_image_header_safe, open_image_safe

logger = logging.getLogger(__name__)

# EXIF Tag IDs
_TAG_EXIF_IFD = 0x8769
_TAG_DATETIME = 306
_TAG_EXPOSURE_TIME = 33434
_TAG_DATETIME_ORIGINAL = 36867
_TAG_DATETIME_DIGITIZED = 36868
_TAG_FLASH = 37385
_TAG_FOCAL_LENGTH_35MM = 41989

_EXIF_MONTH_RE = re.compile(r"^\d{4}[:\-](\d{2})[:\-]\d{2}")

_MATRIX_LOCK = threading.Lock()
_TAG_MATRIX_CACHE: dict[tuple[str, str], np.ndarray] = {}
_CLUTTER_MATRIX_CACHE: dict[str, tuple[np.ndarray, np.ndarray]] = {}

CLUTTER_PROMPTS: tuple[tuple[str, str], ...] = (
    ("screenshot", "a screenshot of a phone or computer screen with app interface and text"),
    ("document", "a photo of a paper document, receipt, invoice, form, or printed text page"),
    ("meme", "an internet meme, graphic collage, or comic with large overlay caption text"),
    ("pocket_shot", "an accidental dark blurry pocket shot, covered lens, or random floor blur"),
    ("motion_blur", "a severely motion-blurred camera-shake photograph with smeared streaks"),
)

NORMAL_PHOTO_BASELINE_PROMPTS: tuple[str, ...] = (
    "a normal photograph of people or nature",
    "a clean outdoor landscape photo",
    "a sharp portrait photograph",
    "an indoor everyday photo",
)


def _to_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    try:
        if isinstance(val, tuple) and len(val) == 2 and val[1]:
            return float(val[0]) / float(val[1])
        return float(val)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _to_int(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def _month_to_season(month: int) -> Optional[str]:
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    if month in (9, 10, 11):
        return "autumn"
    if month in (12, 1, 2):
        return "winter"
    return None


def _is_black_and_white_image(img: Image.Image) -> bool:
    """Fast 64x64 chrominance check to detect monochrome / B&W photos."""
    try:
        if img.mode in ("1", "L", "LA"):
            return True
        thumb = img.copy()
        thumb.thumbnail((64, 64), Image.Resampling.BILINEAR)
        rgb = thumb.convert("RGB")
        arr = np.asarray(rgb, dtype=np.float32)
        if arr.ndim != 3 or arr.shape[2] < 3 or arr.size == 0:
            return False
        chroma = np.max(arr, axis=2) - np.min(arr, axis=2)
        mean_chroma = float(np.mean(chroma))
        p95_chroma = float(np.percentile(chroma, 95))
        return mean_chroma < 3.5 and p95_chroma < 10.0
    except Exception:
        return False


def _read_cached_face_summary(
    image_path: str,
    size: int,
    mtime_ns: int,
) -> Optional[dict[str, Any]]:
    """Reads cached face analysis summary from `HashCache` (`face:v3`) without running inference."""
    if not size or not mtime_ns:
        return None
    cache = get_hash_cache()
    raw = cache.get(image_path, size, mtime_ns, FACE_CACHE_ALGO)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and "face_count" in data:
            return data
    except Exception:
        return None
    return None


def _read_cached_face_count(
    image_path: str,
    size: int,
    mtime_ns: int,
) -> Optional[int]:
    """Reads cached face count from `HashCache` without running inference."""
    summary = _read_cached_face_summary(image_path, size, mtime_ns)
    if summary is not None and "face_count" in summary:
        try:
            return int(summary["face_count"])
        except Exception:
            return None
    return None


def extract_deterministic_tags(
    image_path: str,
    *,
    size: int = 0,
    mtime_ns: int = 0,
    face_count: Optional[int] = None,
    include_season: bool = False,
) -> list[str]:
    """Extracts deterministic (0-hallucination) tag slugs for an image.

    Sources:
    - People/Framing & Expression from cached `face:v3` (`portrait`, `closeup`, `couple`,
      `group`, `smiling`, `eye-contact`).
    - Optics/Technique from EXIF (`wide-angle`, `telephoto`, `long-exposure`, `flash`)
      and fast 64x64 chrominance check (`black-and-white`).
    - Optional Season from EXIF `DateTimeOriginal` (`spring`, `summer`, `autumn`, `winter`).
    """
    slugs: list[str] = []
    seen: set[str] = set()

    def _add(slug: str) -> None:
        if slug and slug not in seen:
            seen.add(slug)
            slugs.append(slug)

    # 1. People / Framing & Expression (cached face:v3 summary — 0ms extra inference)
    face_summary = _read_cached_face_summary(image_path, size, mtime_ns)
    fc = face_count
    if fc is None and face_summary is not None:
        try:
            fc = int(face_summary.get("face_count", 0))
        except Exception:
            fc = None
    if isinstance(fc, int) and fc > 0:
        if fc == 1:
            _add("portrait")
            if face_summary and str(face_summary.get("portrait_type") or "") == "closeup":
                _add("closeup")
        elif fc == 2:
            _add("couple")
        else:
            _add("group")
        if face_summary:
            if bool(face_summary.get("any_smiling")):
                _add("smiling")
            if bool(face_summary.get("any_looking_at_camera")) and not bool(face_summary.get("any_eyes_closed")):
                _add("eye-contact")

    # 2. EXIF Optics & Season + 64x64 B&W check
    if not image_path or not image_path.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
        return slugs

    try:
        lp = win_long_path(image_path)
        with open_image_safe(lp, max_dim=256) as img:
            if getattr(img, "format", None) == "JPEG":
                try:
                    img.draft("RGB", (256, 256))
                except Exception:
                    pass
            if _is_black_and_white_image(img):
                _add("black-and-white")

            base_exif: dict[int, Any] = {}
            sub_exif: dict[int, Any] = {}
            try:
                exif = img.getexif()
                if exif:
                    base_exif = dict(exif)
                    try:
                        ifd = exif.get_ifd(_TAG_EXIF_IFD)
                        if ifd:
                            sub_exif = dict(ifd)
                    except Exception:
                        pass
            except Exception:
                pass
            if not base_exif and not sub_exif and is_raw_path(image_path):
                try:
                    with open_image_header_safe(lp) as hdr_img:
                        hdr_exif = hdr_img.getexif()
                        if hdr_exif:
                            base_exif = dict(hdr_exif)
                            ifd = hdr_exif.get_ifd(_TAG_EXIF_IFD)
                            if ifd:
                                sub_exif = dict(ifd)
                except Exception:
                    pass

            fl35 = _to_float(sub_exif.get(_TAG_FOCAL_LENGTH_35MM) or base_exif.get(_TAG_FOCAL_LENGTH_35MM))
            if fl35 is not None and fl35 > 0:
                if fl35 <= 24.0:
                    _add("wide-angle")
                elif fl35 >= 85.0:
                    _add("telephoto")

            exp = _to_float(sub_exif.get(_TAG_EXPOSURE_TIME) or base_exif.get(_TAG_EXPOSURE_TIME))
            if exp is not None and exp >= 1.0:
                _add("long-exposure")

            flash_val = _to_int(sub_exif.get(_TAG_FLASH) if _TAG_FLASH in sub_exif else base_exif.get(_TAG_FLASH))
            if flash_val is not None and (flash_val & 1) == 1:
                _add("flash")

            if include_season:
                raw_dt = (
                    sub_exif.get(_TAG_DATETIME_ORIGINAL)
                    or base_exif.get(_TAG_DATETIME_ORIGINAL)
                    or sub_exif.get(_TAG_DATETIME_DIGITIZED)
                    or base_exif.get(_TAG_DATETIME)
                )
                if raw_dt is not None:
                    if isinstance(raw_dt, bytes):
                        dt_text = raw_dt.decode("utf-8", errors="ignore").strip("\x00 ").strip()
                    else:
                        dt_text = str(raw_dt).strip("\x00 ").strip()
                    match = _EXIF_MONTH_RE.match(dt_text)
                    if match:
                        season = _month_to_season(int(match.group(1)))
                        if season:
                            _add(season)
    except Exception as e:
        logger.debug("Deterministic tag extraction skipped for %s: %s", image_path, e)

    return slugs


def extract_location_tag(image_path: str) -> Optional[dict[str, Any]]:
    """Extracts an offline reverse-geocoded place dict from EXIF GPS coordinates, if present."""
    if not image_path or not image_path.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
        return None
    try:
        with open_image_header_safe(win_long_path(image_path)) as img:
            gps_lat, gps_lon, _ = _extract_gps_from_img(img)
        if gps_lat is None or gps_lon is None:
            return None
        return reverse_geocode(gps_lat, gps_lon)
    except Exception as e:
        logger.debug("Offline location tag extraction skipped for %s: %s", image_path, e)
        return None


def get_tag_matrix_cache_path(
    cache_dir: str = APP_DIR,
    encoder_id: str = "clip-vit-b32-text-int8",
) -> str:
    """Returns the model-isolated `.npy` cache file path keyed by `encoder_id` + `tag_bank_hash()[:12]`."""
    safe_enc = re.sub(r"[^a-z0-9_-]+", "_", str(encoder_id or "clip-vit-b32-text-int8").strip().lower()).strip("_") or "clip"
    return os.path.join(cache_dir, f"tag_matrix_{safe_enc}_{tag_bank_hash()[:12]}.npy")


def get_or_build_tag_matrix(
    models_dir: str = MODELS_DIR,
    cache_dir: str = APP_DIR,
    encoder_id: str = "clip-vit-b32-text-int8",
) -> Optional[np.ndarray]:
    """Loads or builds the `(N, D)` float32 L2-normalized tag matrix for `encoder_id`.

    Isolates cache files per encoder (e.g. CLIP 512-D vs SigLIP 2 768-D).
    Returns `None` if the requested text encoder is not installed/ready.
    """
    enc_id = str(encoder_id or "clip-vit-b32-text-int8").strip()
    cache_path = get_tag_matrix_cache_path(cache_dir=cache_dir, encoder_id=enc_id)
    mem_key = (os.path.normcase(os.path.abspath(models_dir)), os.path.normcase(os.path.abspath(cache_path)))

    try:
        encoder = get_text_encoder(enc_id, models_dir=models_dir)
    except Exception as e:
        logger.debug("Unknown auto-tagger text encoder %s: %s", enc_id, e)
        return None
    expected_dim = int(getattr(encoder, "embedding_dim", ClipTextEncoder.embedding_dim))

    with _MATRIX_LOCK:
        cached_mem = _TAG_MATRIX_CACHE.get(mem_key)
        if cached_mem is not None and cached_mem.shape == (len(TAG_BANK), expected_dim):
            return cached_mem

        # Try disk cache first
        lp_cache = win_long_path(cache_path)
        if os.path.isfile(lp_cache):
            try:
                with open(lp_cache, "rb") as fh:
                    arr = np.load(fh, allow_pickle=False)
                if (
                    isinstance(arr, np.ndarray)
                    and arr.ndim == 2
                    and arr.shape == (len(TAG_BANK), expected_dim)
                    and arr.dtype == np.float32
                ):
                    _TAG_MATRIX_CACHE[mem_key] = arr
                    return arr
            except Exception as e:
                logger.warning("Failed to load cached tag matrix %s (%s); rebuilding.", cache_path, e)

        if not encoder.is_ready():
            return None

        try:
            vectors: list[np.ndarray] = []
            run_fn = getattr(encoder, "_run_text", None)
            for entry in TAG_BANK:
                prompt = f"a photo of {entry.clip_term}"
                vec = run_fn(prompt) if callable(run_fn) else encoder.encode_query(prompt)
                vectors.append(vec)
            matrix = np.stack(vectors, axis=0).astype(np.float32)
        finally:
            encoder.close()

        # Persist atomically
        try:
            if cache_dir:
                os.makedirs(win_long_path(cache_dir), exist_ok=True)
            tmp_path = f"{cache_path}.{uuid.uuid4().hex[:8]}.tmp"
            lp_tmp = win_long_path(tmp_path)
            with open(lp_tmp, "wb") as fh:
                np.save(fh, matrix)
            os.replace(lp_tmp, lp_cache)
        except OSError as save_err:
            logger.warning("Could not persist tag matrix cache to %s: %s", cache_path, save_err)

        _TAG_MATRIX_CACHE[mem_key] = matrix
        return matrix


def _select_two_tier_tags(
    scores: Optional[np.ndarray],
    deterministic_slugs: list[str],
    existing_tags: list[str],
    *,
    auto_tag_threshold: float = 0.26,
    auto_tag_suggest_threshold: float = 0.22,
    max_per_photo: int = 5,
    language: str = "en",
    max_suggested: int = 5,
    location_tag: Optional[dict[str, Any]] = None,
    person_names: Optional[list[str]] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Applies the Zero-Clutter Two-Tier Budget with per-category caps and Zero-Tag Fallback."""
    lang = "de" if str(language or "en").strip().lower() == "de" else "en"
    max_auto = max(1, int(max_per_photo))
    auto_thresh = float(auto_tag_threshold)
    suggest_thresh = min(float(auto_tag_suggest_threshold), auto_thresh)

    existing_norm: set[str] = {t.strip().lower() for t in existing_tags if isinstance(t, str) and t.strip()}
    existing_leaves: set[str] = {
        t.rsplit("|", 1)[-1].strip().lower()
        for t in existing_tags
        if isinstance(t, str) and t.strip()
    }

    def _is_existing(full_tag: str, slug: str) -> bool:
        return full_tag.lower() in existing_norm or slug.lower() in existing_leaves

    auto_tags: list[dict[str, Any]] = []
    suggested_tags: list[dict[str, Any]] = []
    used_slugs: set[str] = set()

    # Tier 1a: Deterministic tags (0 hallucinations)
    for slug in deterministic_slugs:
        if len(auto_tags) >= max_auto:
            break
        if slug in used_slugs:
            continue
        full_tag = format_hierarchical_tag("auto", slug, deterministic=True)
        det_info = DETERMINISTIC_TAG_LABELS.get(slug)
        cat_group = det_info[2] if det_info else "auto"
        auto_tags.append(
            {
                "tag": full_tag,
                "slug": slug,
                "label": get_tag_label(slug, lang),
                "category": cat_group,
                "score": 1.0,
                "source": "deterministic",
                "existing": _is_existing(full_tag, slug),
            }
        )
        used_slugs.add(slug)

    # Tier 1b: Offline GPS reverse-geocoded place tag (0 hallucinations)
    if isinstance(location_tag, dict) and location_tag.get("tag") and len(auto_tags) < max_auto:
        loc_tag = str(location_tag["tag"])
        loc_label = str(location_tag.get("display") or location_tag.get("city") or loc_tag)
        loc_slug = str(location_tag.get("city") or loc_label).strip().lower()
        if loc_slug and loc_slug not in used_slugs:
            auto_tags.append(
                {
                    "tag": loc_tag,
                    "slug": loc_slug,
                    "label": loc_label,
                    "category": "place",
                    "score": 1.0,
                    "source": "deterministic",
                    "existing": _is_existing(loc_tag, loc_slug),
                }
            )
            used_slugs.add(loc_slug)

    # Tier 1c: Named local people tags (`dupfinder|person|<Name>`, 0 hallucinations)
    for raw_name in person_names or []:
        if len(auto_tags) >= max_auto:
            break
        clean_name = " ".join(str(raw_name or "").replace("|", " ").strip().split())
        if not clean_name:
            continue
        p_slug = f"person:{clean_name.lower()}"
        if p_slug in used_slugs:
            continue
        full_p_tag = f"dupfinder|person|{clean_name}"
        auto_tags.append(
            {
                "tag": full_p_tag,
                "slug": p_slug,
                "label": clean_name,
                "category": "person",
                "score": 1.0,
                "source": "deterministic",
                "existing": _is_existing(full_p_tag, clean_name),
            }
        )
        used_slugs.add(p_slug)

    if scores is None or scores.size != len(TAG_BANK):
        return auto_tags, suggested_tags

    # Sort all AI tag candidates by descending cosine similarity
    order = np.argsort(-scores)
    cat_counts: dict[str, int] = {cat: 0 for cat in CATEGORY_CAPS}

    for idx_val in order:
        idx = int(idx_val)
        score = float(scores[idx])
        if score < suggest_thresh:
            break
        entry = TAG_BANK[idx]
        if entry.slug in used_slugs:
            continue

        full_tag = format_hierarchical_tag(entry.category, entry.slug, deterministic=False)
        item = {
            "tag": full_tag,
            "slug": entry.slug,
            "label": entry.de if lang == "de" else entry.en,
            "category": entry.category,
            "score": round(score, 4),
            "source": "ai",
            "existing": _is_existing(full_tag, entry.slug),
        }

        cap = CATEGORY_CAPS.get(entry.category, 1)
        if score >= auto_thresh and len(auto_tags) < max_auto and cat_counts.get(entry.category, 0) < cap:
            auto_tags.append(item)
            cat_counts[entry.category] = cat_counts.get(entry.category, 0) + 1
            used_slugs.add(entry.slug)
        elif len(suggested_tags) < max_suggested:
            suggested_tags.append(item)
            used_slugs.add(entry.slug)

        if len(auto_tags) >= max_auto and len(suggested_tags) >= max_suggested:
            break

    return auto_tags, suggested_tags


def _resolve_write_target(
    image_path: str,
    catalog_lookup: Optional[Callable[[str], Optional[Any]]] = None,
) -> str:
    if catalog_lookup is None:
        return "xmp_sidecar"
    try:
        cat_meta = catalog_lookup(image_path)
        if cat_meta is not None:
            source = str(getattr(cat_meta, "source", "") or "").strip().lower()
            if source == "darktable":
                return "darktable_bridge"
            if source == "lightroom":
                return "lightroom_bridge"
    except Exception:
        pass
    return "xmp_sidecar"


def suggest_tags_batch(
    paths: list[str],
    *,
    auto_tag_threshold: float = 0.26,
    auto_tag_suggest_threshold: float = 0.22,
    max_per_photo: int = 5,
    include_season: bool = False,
    include_location: bool = True,
    include_people: bool = True,
    language: str = "en",
    xmp_naming: str = "filename",
    models_dir: str = MODELS_DIR,
    cache_dir: str = APP_DIR,
    compute_device: str = "auto",
    catalog_lookup: Optional[Callable[[str], Optional[Any]]] = None,
    face_count_map: Optional[dict[str, int]] = None,
    people_map: Optional[dict[str, list[dict[str, Any]]]] = None,
    cancel_event: Any = None,
    encoder_id: str = "clip-vit-b32-text-int8",
) -> dict[str, Any]:
    """Computes Zero-Clutter Auto-Tag suggestions for a batch of image paths.

    - Reuses cached CLIP image embeddings from `HashCache` and computes missing ones
      via `AIEmbeddingEngine` with `clip-vit-b32-vision-int8.onnx`.
    - Evaluates `image_vec @ tag_matrix.T` in < 1 ms per photo.
    - Enriches each result with deterministic tags, existing `.xmp` tags, and `write_target`.
    """
    lang = "de" if str(language or "en").strip().lower() == "de" else "en"
    naming = normalize_xmp_naming(xmp_naming)

    clean_paths: list[str] = []
    seen_paths: set[str] = set()
    for raw in paths or []:
        if not isinstance(raw, str) or not raw.strip():
            continue
        norm = os.path.normpath(raw.strip())
        key = os.path.normcase(norm)
        if key in seen_paths:
            continue
        seen_paths.add(key)
        clean_paths.append(norm)

    # Stat files for HashCache keys (original unprefixed path + win_long_path I/O)
    stat_map: dict[str, tuple[int, int]] = {}
    embed_items: list[dict[str, Any]] = []
    for p in clean_paths:
        lp = win_long_path(p)
        try:
            if not os.path.isfile(lp):
                continue
            st = os.stat(lp)
            size = int(st.st_size)
            mtime_ns = int(st.st_mtime_ns)
            stat_map[p] = (size, mtime_ns)
            if p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
                embed_items.append({"path": p, "size": size, "mtime_ns": mtime_ns})
        except OSError:
            continue

    enc_id = str(encoder_id or "clip-vit-b32-text-int8").strip()
    is_siglip2 = enc_id == "siglip2-base-text-int8"
    paired_vision = ClipTextEncoder.paired_vision_model
    try:
        enc_probe = get_text_encoder(enc_id, models_dir=models_dir)
        paired_vision = str(getattr(enc_probe, "paired_vision_model", paired_vision) or paired_vision)
        encoder_ready = bool(
            enc_probe.is_ready() and os.path.isfile(os.path.join(models_dir, paired_vision))
        )
    except Exception:
        encoder_ready = is_text_search_ready(models_dir=models_dir)

    clip_ready = encoder_ready
    tag_matrix: Optional[np.ndarray] = None
    vec_by_path: dict[str, np.ndarray] = {}

    if encoder_ready and embed_items:
        tag_matrix = get_or_build_tag_matrix(
            models_dir=models_dir,
            cache_dir=cache_dir,
            encoder_id=enc_id,
        )
        if tag_matrix is not None:
            engine = AIEmbeddingEngine(
                models_dir=models_dir,
                model_name=paired_vision,
                compute_device=compute_device,
            )
            try:
                valid_metas, valid_vecs = engine.compute_embeddings_batch(
                    embed_items,
                    cancel_event=cancel_event,
                )
                for meta, vec in zip(valid_metas, valid_vecs):
                    if vec.size == tag_matrix.shape[1]:
                        vec_by_path[meta["path"]] = vec
            finally:
                engine.close()

    results: list[dict[str, Any]] = []
    for p in clean_paths:
        if cancel_event is not None and cancel_event.is_set():
            break
        if p not in stat_map:
            continue
        size, mtime_ns = stat_map[p]
        existing_tags = read_xmp_tags(p, use_cache=True, preferred_naming=naming)
        fc_override = face_count_map.get(p) if isinstance(face_count_map, dict) else None
        det_slugs = extract_deterministic_tags(
            p,
            size=size,
            mtime_ns=mtime_ns,
            face_count=fc_override,
            include_season=include_season,
        )
        loc_tag = extract_location_tag(p) if include_location else None
        named_people: list[str] = []
        if include_people and isinstance(people_map, dict):
            p_entries = people_map.get(os.path.normcase(os.path.normpath(p))) or people_map.get(p) or []
            seen_p: set[str] = set()
            for pe in p_entries:
                if isinstance(pe, dict) and bool(pe.get("is_named")):
                    pname = str(pe.get("name") or "").strip()
                    if pname and pname.lower() not in seen_p:
                        seen_p.add(pname.lower())
                        named_people.append(pname)

        scores: Optional[np.ndarray] = None
        img_vec = vec_by_path.get(p)
        if img_vec is not None and tag_matrix is not None:
            raw_dots = np.dot(tag_matrix, img_vec)
            if is_siglip2:
                scores = np.array(
                    [calibrate_siglip2_score(float(s)) for s in raw_dots],
                    dtype=np.float32,
                )
            else:
                scores = raw_dots

        auto_tags, suggested_tags = _select_two_tier_tags(
            scores,
            det_slugs,
            existing_tags,
            auto_tag_threshold=auto_tag_threshold,
            auto_tag_suggest_threshold=auto_tag_suggest_threshold,
            max_per_photo=max_per_photo,
            language=lang,
            location_tag=loc_tag,
            person_names=named_people,
        )
        write_target = _resolve_write_target(p, catalog_lookup=catalog_lookup)

        results.append(
            {
                "path": p,
                "name": os.path.basename(p),
                "write_target": write_target,
                "auto_tags": auto_tags,
                "suggested_tags": suggested_tags,
                "existing_tags": existing_tags,
            }
        )

    return {
        "clip_ready": bool(clip_ready and tag_matrix is not None),
        "language": lang,
        "items": results,
    }


def _get_clutter_prompt_matrices(
    models_dir: str = MODELS_DIR,
) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """Returns cached L2-normalized `(clutter_mat, baseline_mat)` CLIP text matrices."""
    key = os.path.normcase(os.path.abspath(models_dir))
    with _MATRIX_LOCK:
        cached = _CLUTTER_MATRIX_CACHE.get(key)
        if cached is not None:
            return cached

        encoder = ClipTextEncoder(models_dir=models_dir)
        if not encoder.is_ready():
            return None
        try:
            c_vecs = [encoder._run_text(prompt) for _, prompt in CLUTTER_PROMPTS]
            n_vecs = [encoder._run_text(prompt) for prompt in NORMAL_PHOTO_BASELINE_PROMPTS]
            clutter_mat = np.stack(c_vecs, axis=0).astype(np.float32)
            normal_mat = np.stack(n_vecs, axis=0).astype(np.float32)
        finally:
            encoder.close()

        _CLUTTER_MATRIX_CACHE[key] = (clutter_mat, normal_mat)
        return clutter_mat, normal_mat


def detect_clutter_batch(
    paths: list[str],
    *,
    compute_device: str = "auto",
    models_dir: str = MODELS_DIR,
    cancel_event: Optional[threading.Event] = None,
    min_score: float = 0.22,
    min_margin: float = 0.025,
) -> dict[str, dict[str, Any]]:
    """Zero-shot OpenCLIP clutter detection (screenshot, document, meme, pocket_shot, motion_blur).

    Reuses `HashCache` CLIP image embeddings when already computed and only flags a photo
    when the best clutter prompt beats the best normal-photo baseline prompt by at least
    `min_margin` and reaches `min_score`.
    Returns `{norm_path: {"clutter_type": str, "clutter_confidence": float}}`.
    """
    if not paths:
        return {}
    matrices = _get_clutter_prompt_matrices(models_dir=models_dir)
    if matrices is None:
        return {}
    clutter_mat, normal_mat = matrices

    embed_items: list[dict[str, Any]] = []
    seen_norm: set[str] = set()
    for raw_p in paths:
        if not isinstance(raw_p, str) or not raw_p.strip():
            continue
        p = raw_p.strip()
        if not p.lower().endswith(SUPPORTED_IMAGE_EXTENSIONS):
            continue
        nk = os.path.normcase(os.path.normpath(p))
        if nk in seen_norm:
            continue
        lp = win_long_path(p)
        if not os.path.isfile(lp):
            continue
        try:
            st = os.stat(lp)
            sz, mt_ns = int(st.st_size), int(st.st_mtime_ns)
        except OSError:
            continue
        seen_norm.add(nk)
        embed_items.append({"path": p, "size": sz, "mtime_ns": mt_ns})

    if not embed_items:
        return {}

    engine = AIEmbeddingEngine(
        models_dir=models_dir,
        model_name=ClipTextEncoder.paired_vision_model,
        compute_device=compute_device,
    )
    try:
        valid_metas, valid_vecs = engine.compute_embeddings_batch(
            embed_items,
            cancel_event=cancel_event,
        )
    finally:
        engine.close()

    if not valid_metas or valid_vecs is None or len(valid_vecs) == 0:
        return {}

    vecs_arr = np.asarray(valid_vecs, dtype=np.float32)
    if vecs_arr.ndim != 2 or vecs_arr.shape[1] != clutter_mat.shape[1]:
        return {}
    norms = np.linalg.norm(vecs_arr, axis=1, keepdims=True)
    vecs_arr = np.divide(vecs_arr, np.where(norms > 1e-12, norms, 1.0))

    clutter_scores = vecs_arr @ clutter_mat.T
    normal_scores = vecs_arr @ normal_mat.T

    # Batch-read cached sharpness (`quality:v5`) to prevent flagging genuinely sharp photos as motion_blur
    sharp_by_norm: dict[str, float] = {}
    try:
        from backend.quality_utils import QUALITY_CACHE_ALGO

        hc = get_hash_cache()
        q_keys = [
            (str(m["path"]), int(m.get("size") or 0), int(m.get("mtime_ns") or 0))
            for m in valid_metas
            if m.get("size") and m.get("mtime_ns")
        ]
        if q_keys:
            raw_q_map = hc.get_many(QUALITY_CACHE_ALGO, q_keys)
            for (kp, _ks, _km), raw_q in raw_q_map.items():
                try:
                    parts = str(raw_q).split("|")
                    if len(parts) >= 2:
                        s_val = float(parts[1])
                        if s_val > 0.0:
                            sharp_by_norm[os.path.normcase(os.path.normpath(kp))] = s_val
                except Exception:
                    continue
    except Exception:
        pass

    flagged: dict[str, dict[str, Any]] = {}
    for idx, meta in enumerate(valid_metas):
        best_c_idx = int(np.argmax(clutter_scores[idx]))
        best_c_score = float(clutter_scores[idx, best_c_idx])
        best_n_score = float(np.max(normal_scores[idx]))
        ctype = CLUTTER_PROMPTS[best_c_idx][0]
        nk = os.path.normcase(os.path.normpath(str(meta["path"])))
        # Stricter gating for motion_blur & pocket_shot to avoid false positives on indoor/party photos
        if ctype in ("motion_blur", "pocket_shot"):
            req_score = max(float(min_score), 0.25)
            req_margin = max(float(min_margin), 0.045)
        else:
            req_score = float(min_score)
            req_margin = float(min_margin)
        if best_c_score < req_score or (best_c_score - best_n_score) < req_margin:
            continue
        if ctype == "motion_blur":
            cached_sharp = sharp_by_norm.get(nk)
            if cached_sharp is not None and cached_sharp >= 140.0:
                continue
        flagged[nk] = {
            "clutter_type": ctype,
            "clutter_confidence": round(best_c_score, 4),
        }
    return flagged


def release_auto_tagger_memory() -> None:
    """Clears cached CLIP tag matrices from RAM and releases CLIP text encoder sessions."""
    with _MATRIX_LOCK:
        _TAG_MATRIX_CACHE.clear()
        _CLUTTER_MATRIX_CACHE.clear()
    try:
        release_text_encoder()
    except Exception as e:
        logger.debug("Failed to release text encoder from auto_tagger: %s", e)
    gc.collect()


__all__ = [
    "CLUTTER_PROMPTS",
    "NORMAL_PHOTO_BASELINE_PROMPTS",
    "detect_clutter_batch",
    "extract_deterministic_tags",
    "extract_location_tag",
    "get_or_build_tag_matrix",
    "get_tag_matrix_cache_path",
    "release_auto_tagger_memory",
    "suggest_tags_batch",
]
