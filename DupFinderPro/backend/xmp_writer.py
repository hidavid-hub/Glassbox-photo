"""Non-destructive, XXE-safe, namespace-preserving `.xmp` sidecar writer & reader (v8.7.0).

Invariants:
- NEVER modifies original media files (`.jpg`, `.jpeg`, `.heic`, RAW, etc.).
- NEVER touches catalog databases (`.lrcat`, `library.db`).
- Rejects `<!DOCTYPE` and `<!ENTITY` declarations on raw bytes prior to XML parsing.
- Preserves all existing XML namespaces (`darktable:`, `crs:`, `exif:`, `tiff:`, `xmp:`,
  `aux:`, `photoshop:`, `dc:`, `lr:`, `rdf:`, `x:`, etc.) and existing nodes/history.
- Uses `win_long_path()` for all filesystem I/O while keeping unprefixed paths as `HashCache` keys.
"""

from __future__ import annotations

import errno
import io
import json
import logging
import math
import os
import re
import threading
import time
import uuid
# XXE is explicitly blocked via _reject_xxe() before any XML parsing.
import xml.etree.ElementTree as ET  # nosec B405
from typing import Any, Optional

from backend.hashing_utils import get_hash_cache
from config import APP_NAME, APP_VERSION
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

XMP_TAGS_CACHE_ALGO = "xmp_tags:v1"

NS_X = "adobe:ns:meta/"
NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
NS_DC = "http://purl.org/dc/elements/1.1/"
NS_LR = "http://ns.adobe.com/lightroom/1.0/"
NS_XMP = "http://ns.adobe.com/xap/1.0/"
NS_IPTC_CORE = "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/"
NS_XML = "http://www.w3.org/XML/1998/namespace"
NS_CRS = "http://ns.adobe.com/camera-raw-settings/1.0/"
NS_DARKTABLE = "http://darktable.sf.net/"
NS_EXIF = "http://ns.adobe.com/exif/1.0/"
NS_XMP_RIGHTS = "http://ns.adobe.com/xap/1.0/rights/"
_NS_EXIF = NS_EXIF

_CRS_DEVELOP_KEYS: frozenset[str] = frozenset(
    {
        "ProcessVersion",
        "WhiteBalance",
        "Temperature",
        "Tint",
        "Exposure",
        "Exposure2012",
        "Contrast",
        "Contrast2012",
        "Highlights2012",
        "Shadows2012",
        "Whites2012",
        "Blacks2012",
        "Texture",
        "Clarity",
        "Clarity2012",
        "Dehaze",
        "Vibrance",
        "Saturation",
        "Sharpness",
        "LuminanceSmoothing",
        "ColorNoiseReduction",
        "CropTop",
        "CropLeft",
        "CropRight",
        "CropBottom",
        "CropAngle",
        "PostCropVignetteAmount",
        "VignetteAmount",
        "GrainAmount",
        "CameraProfile",
        "Look",
        "RetouchAreas",
        "MaskGroupBasedCorrections",
        "GradientBasedCorrections",
        "CircularGradientBasedCorrections",
        "PaintBasedCorrections",
    }
)
_CRS_DEVELOP_PREFIXES: tuple[str, ...] = (
    "ToneCurve",
    "Parametric",
    "SplitToning",
    "ColorGrade",
    "HueAdjustment",
    "SaturationAdjustment",
    "LuminanceAdjustment",
    "Perspective",
    "Upright",
)
_CRS_BOOL_TRUE_KEYS: frozenset[str] = frozenset(
    {"HasSettings", "HasCrop", "ConvertToGrayscale"}
)

VALID_XMP_LABELS: tuple[str, ...] = ("", "Red", "Yellow", "Green", "Blue", "Purple")
_DARKTABLE_COLOR_TO_LABEL: dict[int, str] = {
    0: "Red",
    1: "Yellow",
    2: "Green",
    3: "Blue",
    4: "Purple",
}
_LABEL_TO_DARKTABLE_COLOR: dict[str, int] = {
    v.lower(): k for k, v in _DARKTABLE_COLOR_TO_LABEL.items()
}
_UNSET: Any = object()

_DEFAULT_NAMESPACES: dict[str, str] = {
    "x": NS_X,
    "rdf": NS_RDF,
    "dc": NS_DC,
    "lr": NS_LR,
    "xmp": NS_XMP,
    "Iptc4xmpCore": NS_IPTC_CORE,
    "darktable": NS_DARKTABLE,
    "exif": NS_EXIF,
    "xmpRights": NS_XMP_RIGHTS,
}

_XPACKET_BEGIN_DEFAULT = '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
_XPACKET_END_DEFAULT = '<?xpacket end="w"?>'

_XPACKET_BEGIN_RE = re.compile(rb"^\s*(<\?xpacket\s+begin=.*?\?>)", re.DOTALL | re.IGNORECASE)
_XPACKET_END_RE = re.compile(rb"(<\?xpacket\s+end=.*?\?>)\s*$", re.DOTALL | re.IGNORECASE)
_XML_DECL_RE = re.compile(rb"^\s*<\?xml\s+.*?\?>\s*", re.DOTALL | re.IGNORECASE)
_ILLEGAL_XML_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_NS_LOCK = threading.Lock()
_PATH_LOCKS_GUARD = threading.Lock()
_PATH_LOCKS: dict[str, threading.RLock] = {}
_MAX_PATH_LOCKS = 2048
_XMP_TMP_RE = re.compile(r"\.xmp\.[0-9a-f]{8}\.tmp$", re.IGNORECASE)


def _get_xmp_write_lock(xmp_path: str) -> threading.RLock:
    """Returns a re-entrant per-path write lock to prevent lost updates on concurrent XMP edits."""
    key = os.path.normcase(os.path.normpath(os.path.abspath(xmp_path)))
    with _PATH_LOCKS_GUARD:
        lock = _PATH_LOCKS.get(key)
        if lock is None:
            if len(_PATH_LOCKS) >= _MAX_PATH_LOCKS:
                # Evict unlocked entries when pool grows large
                for old_key, old_lock in list(_PATH_LOCKS.items()):
                    if old_lock.acquire(blocking=False):
                        old_lock.release()
                        _PATH_LOCKS.pop(old_key, None)
                        if len(_PATH_LOCKS) < _MAX_PATH_LOCKS // 2:
                            break
            lock = threading.RLock()
            _PATH_LOCKS[key] = lock
        return lock


def _backup_corrupt_xmp(xmp_path: str, raw_bytes: bytes) -> Optional[str]:
    """Saves unreadable/corrupt XMP bytes to `<xmp_path>.bak.<ts>` before rebuilding cleanly."""
    if not xmp_path or not raw_bytes:
        return None
    ts = int(time.time())
    bak_path = f"{xmp_path}.bak.{ts}"
    lp_bak = win_long_path(bak_path)
    if os.path.exists(lp_bak):
        bak_path = f"{xmp_path}.bak.{ts}.{uuid.uuid4().hex[:6]}"
        lp_bak = win_long_path(bak_path)
    try:
        with open(lp_bak, "wb") as fh:
            fh.write(raw_bytes)
        logger.warning(
            "Corrupt XMP sidecar backed up to %s; rebuilding clean XMP structure.",
            bak_path,
        )
        return bak_path
    except OSError as exc:
        logger.warning("Failed to back up corrupt XMP sidecar %s: %s", xmp_path, exc)
        return None
_TRANSIENT_WINERRORS: frozenset[int] = frozenset({5, 32, 33})
_TRANSIENT_ERRNOS: frozenset[int] = frozenset(
    {errno.EACCES, errno.EPERM, errno.EBUSY}
)


def _is_transient_lock_error(exc: OSError) -> bool:
    """Returns True when an OSError represents a transient file-sharing lock (Defender/DT/LR)."""
    if isinstance(exc, PermissionError):
        return True
    winerr = getattr(exc, "winerror", None)
    if winerr in _TRANSIENT_WINERRORS:
        return True
    return getattr(exc, "errno", None) in _TRANSIENT_ERRNOS


def _atomic_write_xmp_bytes(
    xmp_path: str,
    payload: bytes,
    *,
    max_retries: int = 5,
    base_delay_sec: float = 0.03,
) -> None:
    """Atomically writes `payload` to `xmp_path` with fsync, Windows lock-retry, and temp cleanup."""
    parent_dir = os.path.dirname(xmp_path)
    if parent_dir:
        os.makedirs(win_long_path(parent_dir), exist_ok=True)

    lp_xmp = win_long_path(xmp_path)
    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
    lp_tmp = win_long_path(tmp_path)
    attempts = max(1, int(max_retries) + 1)

    try:
        with open(lp_tmp, "wb") as fh:
            fh.write(payload)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass

        for attempt in range(attempts):
            try:
                os.replace(lp_tmp, lp_xmp)
                return
            except OSError as exc:
                if attempt + 1 >= attempts or not _is_transient_lock_error(exc):
                    raise
                delay = max(0.0, float(base_delay_sec)) * (2 ** attempt)
                logger.debug(
                    "XMP replace locked for %s (attempt %d/%d): %s; retrying in %.3fs",
                    xmp_path,
                    attempt + 1,
                    attempts,
                    exc,
                    delay,
                )
                if delay > 0:
                    time.sleep(delay)
    except Exception:
        try:
            if os.path.exists(lp_tmp):
                os.remove(lp_tmp)
        except OSError:
            pass
        raise


def cleanup_stale_xmp_temps(directory: str, max_age_sec: float = 3600.0) -> int:
    """Removes orphaned `*.xmp.<8hex>.tmp` files older than `max_age_sec` in `directory`."""
    if not directory or not os.path.isdir(win_long_path(directory)):
        return 0
    cutoff = time.time() - max(0.0, float(max_age_sec))
    removed = 0
    try:
        with os.scandir(win_long_path(directory)) as it:
            for entry in it:
                if not _XMP_TMP_RE.search(entry.name):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                    if st.st_mtime <= cutoff:
                        os.remove(entry.path)
                        removed += 1
                except OSError:
                    continue
    except OSError:
        return removed
    return removed


def normalize_xmp_naming(naming: Optional[str]) -> str:
    """Normalizes XMP sidecar naming convention to `'filename'` (darktable) or `'stem'` (Adobe)."""
    if isinstance(naming, str) and naming.strip().lower() == "stem":
        return "stem"
    return "filename"


def resolve_xmp_sidecar_path(image_path: str, naming: str = "filename") -> str:
    """Computes the target `.xmp` sidecar path for `image_path`.

    - `"filename"` (default, darktable standard): `<image_path>.xmp` (e.g. `IMG_1234.JPG.xmp`)
    - `"stem"` (Adobe/Lightroom standard): `<stem>.xmp` (e.g. `IMG_1234.xmp`)
    """
    if not isinstance(image_path, str) or not image_path.strip():
        raise ValueError("image_path must be a non-empty string.")
    norm = os.path.normpath(image_path.strip())
    mode = normalize_xmp_naming(naming)
    if mode == "stem":
        stem, _ext = os.path.splitext(norm)
        return f"{stem}.xmp"
    return f"{norm}.xmp"


def find_all_existing_xmp_sidecars(
    image_path: str,
    preferred_naming: str = "filename",
) -> list[str]:
    """Returns all existing `.xmp` sidecars for `image_path` (preferred naming first, deduplicated)."""
    if not isinstance(image_path, str) or not image_path.strip():
        return []
    pref = normalize_xmp_naming(preferred_naming)
    fallback = "stem" if pref == "filename" else "filename"
    found: list[str] = []
    seen: set[str] = set()
    for mode in (pref, fallback):
        cand = resolve_xmp_sidecar_path(image_path, naming=mode)
        key = os.path.normcase(os.path.normpath(cand))
        if key in seen:
            continue
        try:
            if os.path.isfile(win_long_path(cand)):
                seen.add(key)
                found.append(cand)
        except OSError:
            continue
    return found


def find_existing_xmp_sidecar(
    image_path: str,
    preferred_naming: str = "filename",
) -> Optional[str]:
    """Finds an existing `.xmp` sidecar, checking preferred naming first and fallback second."""
    all_found = find_all_existing_xmp_sidecars(image_path, preferred_naming=preferred_naming)
    return all_found[0] if all_found else None


def _normalize_xmp_bytes(raw: bytes) -> bytes:
    """Normalizes UTF-16/UTF-8 BOM XMP bytes to UTF-8 with LF line endings."""
    if not raw:
        return b""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        text = raw.decode("utf-16", errors="replace")
        body = text.lstrip("\ufeff").encode("utf-8")
    elif raw.startswith(b"\xef\xbb\xbf"):
        body = raw[3:]
    else:
        body = raw
    return body.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _sanitize_xml_text(text: str) -> str:
    """Strips illegal XML 1.0 control characters while preserving tabs and newlines."""
    if not text:
        return ""
    return _ILLEGAL_XML_CTRL_RE.sub("", text)


def _reject_xxe(raw: bytes) -> None:
    """Rejects XML containing DOCTYPE or ENTITY declarations to prevent XXE/Billion-Laughs."""
    lower = _normalize_xmp_bytes(raw).lower()
    if b"<!doctype" in lower or b"<!entity" in lower:
        raise ValueError("Refusing to parse XMP containing DOCTYPE or ENTITY declarations.")


def _strip_xpacket_wrappers(raw: bytes) -> tuple[str, bytes, str]:
    """Extracts leading/trailing `<?xpacket ...?>` PIs and returns `(begin_pi, xml_body, end_pi)`."""
    body = _normalize_xmp_bytes(raw)

    begin_pi = _XPACKET_BEGIN_DEFAULT
    end_pi = _XPACKET_END_DEFAULT

    m_begin = _XPACKET_BEGIN_RE.match(body)
    if m_begin:
        begin_pi = m_begin.group(1).decode("utf-8", errors="replace")
        body = body[m_begin.end():]

    m_end = _XPACKET_END_RE.search(body)
    if m_end:
        end_pi = m_end.group(1).decode("utf-8", errors="replace")
        body = body[: m_end.start()]

    body = _XML_DECL_RE.sub(b"", body).strip()
    return begin_pi, body, end_pi


def _collect_namespaces(xml_body: bytes) -> dict[str, str]:
    """Collects all `xmlns:*` prefix->URI bindings from `xml_body` using `ET.iterparse`."""
    found: dict[str, str] = {}
    for _event, item in ET.iterparse(io.BytesIO(xml_body), events=("start-ns",)):  # nosec B314
        prefix, uri = item
        if uri and prefix not in found:
            found[prefix] = uri
    return found


def _register_namespaces_locked(ns_map: dict[str, str]) -> None:
    """Registers standard XMP namespaces plus any namespaces discovered in the source document."""
    merged = dict(_DEFAULT_NAMESPACES)
    for prefix, uri in ns_map.items():
        if uri:
            merged[prefix] = uri
    for prefix, uri in merged.items():
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            pass


def _clean_tag_list(tags: list[str]) -> list[str]:
    cleaned: list[str] = []
    seen_low: set[str] = set()
    for raw in tags or []:
        if not isinstance(raw, str):
            continue
        sanitized = _sanitize_xml_text(raw).strip()
        if not sanitized:
            continue
        if "|" in sanitized:
            parts = [seg.strip() for seg in sanitized.split("|") if seg.strip()]
            t = "|".join(parts)
        else:
            t = sanitized
        if not t:
            continue
        key = t.lower()
        if key in seen_low:
            continue
        seen_low.add(key)
        cleaned.append(t)
    return cleaned


def _leaf_tag(tag: str) -> str:
    """Extracts the leaf segment from a hierarchical `|`-delimited tag."""
    if "|" in tag:
        leaf = tag.rsplit("|", 1)[-1].strip()
        return leaf or tag.strip()
    return tag.strip()


def _ensure_rdf_description(root: ET.Element) -> ET.Element:
    rdf_tag = f"{{{NS_RDF}}}RDF"
    desc_tag = f"{{{NS_RDF}}}Description"

    if root.tag == rdf_tag:
        rdf_el = root
    else:
        rdf_el = root.find(rdf_tag)
        if rdf_el is None:
            rdf_el = ET.SubElement(root, rdf_tag)

    desc_el = rdf_el.find(desc_tag)
    if desc_el is None:
        desc_el = ET.SubElement(rdf_el, desc_tag)
        desc_el.set(f"{{{NS_RDF}}}about", "")
    return desc_el


def _find_or_create_bag(root: ET.Element, default_desc: ET.Element, prop_qname: str) -> ET.Element:
    """Finds an existing `rdf:Bag` for `prop_qname` across any `rdf:Description`, or creates one."""
    bag_tag = f"{{{NS_RDF}}}Bag"
    desc_tag = f"{{{NS_RDF}}}Description"

    target_prop: Optional[ET.Element] = None
    for desc in root.iter(desc_tag):
        prop = desc.find(prop_qname)
        if prop is not None:
            target_prop = prop
            break

    if target_prop is None:
        target_prop = ET.SubElement(default_desc, prop_qname)

    bag = target_prop.find(bag_tag)
    if bag is None:
        bag = ET.SubElement(target_prop, bag_tag)
    return bag


def _merge_into_bag(bag: ET.Element, values: list[str]) -> int:
    """Appends missing values as `<rdf:li>` elements into `bag`. Returns count added."""
    li_tag = f"{{{NS_RDF}}}li"
    existing: set[str] = set()
    for li in bag.findall(li_tag):
        if li.text is not None:
            txt = li.text.strip()
            if txt:
                existing.add(txt)

    added = 0
    for val in values:
        if not val or val in existing:
            continue
        li_el = ET.SubElement(bag, li_tag)
        li_el.text = val
        existing.add(val)
        added += 1
    return added


def merge_tags_into_xmp_bytes(
    existing_bytes: Optional[bytes],
    tags: list[str],
) -> bytes:
    """Merges `tags` into `existing_bytes` (or creates a fresh valid XMP document if `None`).

    - Writes leaf tags (e.g. `mountain`, `portrait`) into `dc:subject` (`rdf:Bag`).
    - Writes full hierarchical tags (e.g. `dupfinder|ai|scene|mountain`) into
      `lr:hierarchicalSubject` (`rdf:Bag`).
    - Preserves all existing XML nodes, attributes, and namespaces without overwriting.
    """
    clean_tags = _clean_tag_list(tags)
    leaf_tags: list[str] = []
    seen_leaves: set[str] = set()
    for t in clean_tags:
        lf = _leaf_tag(t)
        if lf and lf not in seen_leaves:
            seen_leaves.add(lf)
            leaf_tags.append(lf)

    begin_pi = _XPACKET_BEGIN_DEFAULT
    end_pi = _XPACKET_END_DEFAULT
    discovered_ns: dict[str, str] = {}

    if existing_bytes is not None and existing_bytes.strip():
        _reject_xxe(existing_bytes)
        begin_pi, xml_body, end_pi = _strip_xpacket_wrappers(existing_bytes)
        if xml_body:
            discovered_ns = _collect_namespaces(xml_body)
            root = ET.fromstring(xml_body)  # nosec B314
        else:
            root = ET.Element(f"{{{NS_X}}}xmpmeta")
            root.set(f"{{{NS_X}}}xmptk", APP_NAME)
    else:
        root = ET.Element(f"{{{NS_X}}}xmpmeta")
        root.set(f"{{{NS_X}}}xmptk", APP_NAME)

    desc_el = _ensure_rdf_description(root)
    if existing_bytes is None or not existing_bytes.strip():
        creator_q = f"{{{NS_XMP}}}CreatorTool"
        if creator_q not in desc_el.attrib and desc_el.find(creator_q) is None:
            desc_el.set(creator_q, f"{APP_NAME} {APP_VERSION}")
    if leaf_tags:
        dc_bag = _find_or_create_bag(root, desc_el, f"{{{NS_DC}}}subject")
        _merge_into_bag(dc_bag, leaf_tags)
    if clean_tags:
        lr_bag = _find_or_create_bag(root, desc_el, f"{{{NS_LR}}}hierarchicalSubject")
        _merge_into_bag(lr_bag, clean_tags)

    with _NS_LOCK:
        _register_namespaces_locked(discovered_ns)
        try:
            ET.indent(root, space=" ")
        except AttributeError:
            pass
        serialized = ET.tostring(root, encoding="utf-8")

    return (
        begin_pi.encode("utf-8")
        + b"\n"
        + serialized
        + b"\n"
        + end_pi.encode("utf-8")
        + b"\n"
    )


def write_xmp_tags_atomic(
    image_path: str,
    tags: list[str],
    naming: str = "filename",
) -> dict[str, Any]:
    """Atomically merges `tags` into the `.xmp` sidecar for `image_path` via `.tmp` + `os.replace`.

    If a sidecar already exists (under either naming convention), updates it in place
    to avoid creating duplicate conflicting sidecars. Serialized per sidecar path to
    prevent lost updates under concurrent edits, and backs up corrupt XML before rebuild.
    """
    clean_tags = _clean_tag_list(tags)
    all_sidecars = find_all_existing_xmp_sidecars(image_path, preferred_naming=naming)
    xmp_path = all_sidecars[0] if all_sidecars else resolve_xmp_sidecar_path(image_path, naming=naming)
    alt_sidecars = all_sidecars[1:] if len(all_sidecars) > 1 else []

    with _get_xmp_write_lock(xmp_path):
        existing_bytes: Optional[bytes] = None
        backup_path: Optional[str] = None
        lp_xmp = win_long_path(xmp_path)
        if os.path.isfile(lp_xmp):
            with open(lp_xmp, "rb") as fh:
                existing_bytes = fh.read()

        try:
            new_bytes = merge_tags_into_xmp_bytes(existing_bytes, clean_tags)
        except ET.ParseError:
            if existing_bytes:
                backup_path = _backup_corrupt_xmp(xmp_path, existing_bytes)
            new_bytes = merge_tags_into_xmp_bytes(None, clean_tags)

        _atomic_write_xmp_bytes(xmp_path, new_bytes)

    result: dict[str, Any] = {
        "xmp_path": xmp_path,
        "created": existing_bytes is None,
        "tags_written": clean_tags,
        "bytes_written": len(new_bytes),
    }
    if backup_path:
        result["backup_path"] = backup_path
    if alt_sidecars:
        result["alternate_sidecars"] = alt_sidecars
    return result


def _extract_xmp_tags_from_root(root: ET.Element) -> list[str]:
    """Extracts deduplicated tags from a parsed XMP root (`lr:hierarchicalSubject` + `dc:subject`)."""
    li_tag = f"{{{NS_RDF}}}li"
    lr_tag = f"{{{NS_LR}}}hierarchicalSubject"
    dc_tag = f"{{{NS_DC}}}subject"

    hierarchical: list[str] = []
    seen_full: set[str] = set()
    covered_leaves: set[str] = set()

    for prop in root.iter(lr_tag):
        for li in prop.iter(li_tag):
            if li.text is not None:
                val = li.text.strip()
                if val and val not in seen_full:
                    seen_full.add(val)
                    hierarchical.append(val)
                    covered_leaves.add(_leaf_tag(val).lower())

    extra_dc: list[str] = []
    for prop in root.iter(dc_tag):
        for li in prop.iter(li_tag):
            if li.text is not None:
                val = li.text.strip()
                if not val or val in seen_full:
                    continue
                if val.lower() in covered_leaves:
                    continue
                seen_full.add(val)
                extra_dc.append(val)

    return [*hierarchical, *extra_dc]


def parse_xmp_tags_from_bytes(raw: bytes) -> list[str]:
    """Extracts deduplicated tags from raw XMP bytes (`lr:hierarchicalSubject` + `dc:subject`)."""
    if not raw or not raw.strip():
        return []
    _reject_xxe(raw)
    _begin_pi, xml_body, _end_pi = _strip_xpacket_wrappers(raw)
    if not xml_body:
        return []

    root = ET.fromstring(xml_body)  # nosec B314
    return _extract_xmp_tags_from_root(root)


def read_xmp_tags(
    image_path: str,
    use_cache: bool = True,
    preferred_naming: str = "filename",
) -> list[str]:
    """Reads existing `.xmp` sidecar tags for `image_path` (cached in `HashCache`).

    Uses original unprefixed `xmp_path` as `HashCache` key and `win_long_path()` for file I/O.
    """
    xmp_path = find_existing_xmp_sidecar(image_path, preferred_naming=preferred_naming)
    if not xmp_path:
        return []

    lp_xmp = win_long_path(xmp_path)
    try:
        st = os.stat(lp_xmp)
        size = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)
    except OSError:
        return []

    cache = get_hash_cache() if use_cache else None
    if cache is not None and size > 0 and mtime_ns > 0:
        cached = cache.get(xmp_path, size, mtime_ns, XMP_TAGS_CACHE_ALGO)
        if cached is not None:
            try:
                parsed = json.loads(cached)
                if isinstance(parsed, list):
                    return [str(t) for t in parsed if isinstance(t, str) and t.strip()]
            except Exception:
                pass

    try:
        with open(lp_xmp, "rb") as fh:
            raw = fh.read()
        tags = parse_xmp_tags_from_bytes(raw)
    except Exception as e:
        logger.debug("Failed to read XMP tags from %s: %s", xmp_path, e)
        return []

    if cache is not None and size > 0 and mtime_ns > 0:
        try:
            cache.set(xmp_path, size, mtime_ns, XMP_TAGS_CACHE_ALGO, json.dumps(tags))
        except Exception:
            pass

    return tags


def _normalize_xmp_label(raw: Any) -> str:
    if raw is None:
        return ""
    s = str(raw).strip()
    if not s:
        return ""
    for valid in VALID_XMP_LABELS:
        if valid and s.lower() == valid.lower():
            return valid
    return s[:32]


def _extract_alt_text(root: ET.Element, prop_qname: str) -> str:
    """Extracts text from `<dc:title><rdf:Alt><rdf:li ...>` (preferring `x-default`)."""
    li_tag = f"{{{NS_RDF}}}li"
    lang_attr = f"{{{NS_XML}}}lang"
    fallback_text = ""
    for prop in root.iter(prop_qname):
        for li in prop.iter(li_tag):
            if li.text is None:
                continue
            txt = li.text.strip()
            if not txt:
                continue
            if li.get(lang_attr, "").lower() == "x-default":
                return txt
            if not fallback_text:
                fallback_text = txt
        if prop.text and prop.text.strip() and not fallback_text:
            fallback_text = prop.text.strip()
    return fallback_text


def _extract_darktable_colorlabel(root: ET.Element) -> str:
    """Extracts the primary color label from `<darktable:colorlabels><rdf:Seq><rdf:li>0..4</rdf:li>`."""
    dt_color_q = f"{{{NS_DARKTABLE}}}colorlabels"
    li_tag = f"{{{NS_RDF}}}li"
    for prop in root.iter(dt_color_q):
        for li in prop.iter(li_tag):
            if li.text is None:
                continue
            try:
                code = int(str(li.text).strip())
            except ValueError:
                continue
            mapped = _DARKTABLE_COLOR_TO_LABEL.get(code)
            if mapped:
                return mapped
    return ""


def _set_darktable_colorlabel(root: ET.Element, default_desc: ET.Element, label: str) -> None:
    """Synchronizes `<darktable:colorlabels>` with a standard XMP color label (`Red..Purple` or empty)."""
    desc_tag = f"{{{NS_RDF}}}Description"
    dt_color_q = f"{{{NS_DARKTABLE}}}colorlabels"
    seq_tag = f"{{{NS_RDF}}}Seq"
    li_tag = f"{{{NS_RDF}}}li"

    for d in root.iter(desc_tag):
        for child in list(d.findall(dt_color_q)):
            d.remove(child)

    code = _LABEL_TO_DARKTABLE_COLOR.get(str(label or "").strip().lower())
    if code is None:
        return

    prop = ET.SubElement(default_desc, dt_color_q)
    seq = ET.SubElement(prop, seq_tag)
    li = ET.SubElement(seq, li_tag)
    li.text = str(code)


_GPS_COORD_RE = re.compile(
    r"^\s*([+-]?\d+(?:\.\d+)?)\s*(?:[,°\s]\s*(\d+(?:\.\d+)?))?(?:\s*[,′'\s]\s*(\d+(?:\.\d+)?))?\s*([NSEWnsew])?\s*$"
)


def format_xmp_gps_coord(value: float, is_lat: bool) -> str:
    """Formats decimal degrees into Adobe XMP DDM format (`DD,MM.MMMMN` / `DDD,MM.MMMMW`)."""
    if isinstance(value, bool):
        raise ValueError("GPS coordinate must be a numeric degree value.")
    try:
        val = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("GPS coordinate must be a numeric degree value.") from exc
    if not math.isfinite(val):
        raise ValueError("GPS coordinate must be finite.")
    limit = 90.0 if is_lat else 180.0
    if not (-limit <= val <= limit):
        axis = "latitude" if is_lat else "longitude"
        raise ValueError(f"GPS {axis} out of range [{-limit}, {limit}]: {val}")

    if is_lat:
        hemi = "N" if val >= 0.0 else "S"
    else:
        hemi = "E" if val >= 0.0 else "W"

    abs_val = abs(val)
    deg = int(abs_val)
    minutes = (abs_val - deg) * 60.0
    if round(minutes, 4) >= 60.0:
        deg += 1
        minutes = 0.0
    return f"{deg},{minutes:07.4f}{hemi}"


def parse_xmp_gps_coord(raw: str, ref: Optional[str] = None) -> Optional[float]:
    """Parses Adobe XMP DDM (`48,46.5480N`), DMS (`48,46,32.88N`), or decimal GPS strings to float degrees."""
    if raw is None or not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None

    m = _GPS_COORD_RE.match(text)
    if not m:
        return None

    deg_s, min_s, sec_s, inline_hemi = m.groups()
    try:
        deg_f = float(deg_s)
        min_f = float(min_s) if min_s is not None else 0.0
        sec_f = float(sec_s) if sec_s is not None else 0.0
    except ValueError:
        return None

    if not (math.isfinite(deg_f) and math.isfinite(min_f) and math.isfinite(sec_f)):
        return None
    if min_f < 0.0 or min_f >= 60.0 or sec_f < 0.0 or sec_f >= 60.0:
        return None

    hemi = (inline_hemi or "").upper()
    if not hemi and isinstance(ref, str) and ref.strip():
        cand = ref.strip().upper()[0]
        if cand in ("N", "S", "E", "W"):
            hemi = cand

    sign = -1.0 if deg_f < 0.0 else 1.0
    magnitude = abs(deg_f) + (min_f / 60.0) + (sec_f / 3600.0)

    if hemi in ("S", "W"):
        result = -magnitude
    elif hemi in ("N", "E"):
        result = magnitude
    else:
        result = sign * magnitude

    limit = 90.0 if hemi in ("N", "S") else 180.0
    if not (-limit <= result <= limit):
        return None
    return round(result, 7)


_GPS_ALT_RATIONAL_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*$")
_GPS_ALT_NUM_RE = re.compile(r"^\s*([+-]?\d+(?:\.\d+)?)\s*(?:m|meters?)?\s*$", re.IGNORECASE)


def parse_xmp_gps_altitude(raw_alt: Optional[str], raw_ref: Optional[str] = None) -> Optional[float]:
    """Parses EXIF/XMP `exif:GPSAltitude` (`16205/10` or decimal) + `exif:GPSAltitudeRef` (`0`/`1`) into meters."""
    if raw_alt is None or not isinstance(raw_alt, str):
        return None
    text = raw_alt.strip()
    if not text:
        return None

    val: Optional[float] = None
    m_rat = _GPS_ALT_RATIONAL_RE.match(text)
    if m_rat:
        try:
            num = float(m_rat.group(1))
            den = float(m_rat.group(2))
            if den > 0.0:
                val = num / den
        except ValueError:
            return None
    else:
        m_num = _GPS_ALT_NUM_RE.match(text)
        if m_num:
            try:
                val = float(m_num.group(1))
            except ValueError:
                return None

    if val is None or not math.isfinite(val):
        return None

    ref_str = str(raw_ref or "").strip()
    if ref_str == "1" and val > 0.0:
        val = -val

    if not (-1000.0 <= val <= 15000.0):
        return None
    return round(val, 2)


def _extract_desc_text(desc: ET.Element, qname: str) -> Optional[str]:
    val = desc.get(qname)
    if val is None:
        el = desc.find(qname)
        if el is not None and el.text is not None:
            val = el.text
    if val is None:
        return None
    s = str(val).strip()
    return s if s else None


def _extract_xmp_metadata_from_root(root: ET.Element) -> dict[str, Any]:
    desc_tag = f"{{{NS_RDF}}}Description"
    rating_q = f"{{{NS_XMP}}}Rating"
    label_q = f"{{{NS_XMP}}}Label"
    loc_q = f"{{{NS_IPTC_CORE}}}Location"
    gps_lat_q = f"{{{NS_EXIF}}}GPSLatitude"
    gps_lon_q = f"{{{NS_EXIF}}}GPSLongitude"
    gps_lat_ref_q = f"{{{NS_EXIF}}}GPSLatitudeRef"
    gps_lon_ref_q = f"{{{NS_EXIF}}}GPSLongitudeRef"
    gps_alt_q = f"{{{NS_EXIF}}}GPSAltitude"
    gps_alt_ref_q = f"{{{NS_EXIF}}}GPSAltitudeRef"

    rating_val: Optional[int] = None
    label_val: str = ""
    location_val: str = ""
    raw_gps_lat: Optional[str] = None
    raw_gps_lon: Optional[str] = None
    raw_gps_lat_ref: Optional[str] = None
    raw_gps_lon_ref: Optional[str] = None
    raw_gps_alt: Optional[str] = None
    raw_gps_alt_ref: Optional[str] = None

    for desc in root.iter(desc_tag):
        if rating_val is None:
            raw_r = desc.get(rating_q)
            if raw_r is None:
                r_el = desc.find(rating_q)
                if r_el is not None and r_el.text is not None:
                    raw_r = r_el.text
            if raw_r is not None:
                try:
                    rating_val = max(-1, min(5, int(round(float(str(raw_r).strip())))))
                except (ValueError, TypeError):
                    rating_val = None
        if not label_val:
            raw_l = desc.get(label_q)
            if raw_l is None:
                l_el = desc.find(label_q)
                if l_el is not None and l_el.text is not None:
                    raw_l = l_el.text
            if raw_l is not None and str(raw_l).strip():
                label_val = _normalize_xmp_label(raw_l)
        if not location_val:
            raw_loc = desc.get(loc_q)
            if raw_loc is None:
                loc_el = desc.find(loc_q)
                if loc_el is not None and loc_el.text is not None:
                    raw_loc = loc_el.text
            if raw_loc is not None and str(raw_loc).strip():
                location_val = str(raw_loc).strip()
        if raw_gps_lat is None:
            raw_gps_lat = _extract_desc_text(desc, gps_lat_q)
        if raw_gps_lon is None:
            raw_gps_lon = _extract_desc_text(desc, gps_lon_q)
        if raw_gps_lat_ref is None:
            raw_gps_lat_ref = _extract_desc_text(desc, gps_lat_ref_q)
        if raw_gps_lon_ref is None:
            raw_gps_lon_ref = _extract_desc_text(desc, gps_lon_ref_q)
        if raw_gps_alt is None:
            raw_gps_alt = _extract_desc_text(desc, gps_alt_q)
        if raw_gps_alt_ref is None:
            raw_gps_alt_ref = _extract_desc_text(desc, gps_alt_ref_q)

    if not label_val:
        label_val = _extract_darktable_colorlabel(root)

    gps_lat = parse_xmp_gps_coord(raw_gps_lat, ref=raw_gps_lat_ref) if raw_gps_lat else None
    if gps_lat is not None and not (-90.0 <= gps_lat <= 90.0):
        gps_lat = None
    gps_lon = parse_xmp_gps_coord(raw_gps_lon, ref=raw_gps_lon_ref) if raw_gps_lon else None
    if gps_lon is not None and not (-180.0 <= gps_lon <= 180.0):
        gps_lon = None
    gps_alt = parse_xmp_gps_altitude(raw_gps_alt, raw_gps_alt_ref) if raw_gps_alt else None

    title_val = _extract_alt_text(root, f"{{{NS_DC}}}title")
    desc_val = _extract_alt_text(root, f"{{{NS_DC}}}description")
    creator_val = _extract_seq_first_text(root, f"{{{NS_DC}}}creator")
    rights_val = _extract_alt_text(root, f"{{{NS_DC}}}rights")
    usage_terms_val = _extract_alt_text(root, f"{{{NS_XMP_RIGHTS}}}UsageTerms")
    return {
        "rating": rating_val,
        "label": label_val,
        "title": title_val,
        "description": desc_val,
        "location": location_val,
        "creator": creator_val,
        "rights": rights_val,
        "usage_terms": usage_terms_val,
        "gps_lat": gps_lat,
        "gps_lon": gps_lon,
        "gps_alt": gps_alt,
    }


def _is_crs_develop_key(local_name: str) -> bool:
    return local_name in _CRS_DEVELOP_KEYS or local_name.startswith(_CRS_DEVELOP_PREFIXES)


def _detect_xmp_develop_edits_from_root(root: ET.Element) -> dict[str, Any]:
    """Detects Lightroom Camera Raw (`crs:`) or darktable (`darktable:history`) develop edits."""
    crs_prefix = f"{{{NS_CRS}}}"
    crs_prefix_len = len(crs_prefix)
    dt_history_tag = f"{{{NS_DARKTABLE}}}history"
    rdf_li_tag = f"{{{NS_RDF}}}li"

    for elem in root.iter():
        for attr_name, attr_val in elem.attrib.items():
            if not attr_name.startswith(crs_prefix):
                continue
            local = attr_name[crs_prefix_len:]
            if local in _CRS_BOOL_TRUE_KEYS:
                if str(attr_val or "").strip().lower() in ("true", "1"):
                    return {"xmp_edited": True, "edit_source": "Lightroom XMP"}
            elif _is_crs_develop_key(local):
                return {"xmp_edited": True, "edit_source": "Lightroom XMP"}

        if isinstance(elem.tag, str) and elem.tag.startswith(crs_prefix):
            local = elem.tag[crs_prefix_len:]
            if local in _CRS_BOOL_TRUE_KEYS:
                if str(elem.text or "").strip().lower() in ("true", "1"):
                    return {"xmp_edited": True, "edit_source": "Lightroom XMP"}
            elif _is_crs_develop_key(local):
                return {"xmp_edited": True, "edit_source": "Lightroom XMP"}

    for hist_el in root.iter(dt_history_tag):
        if any(True for _ in hist_el.iter(rdf_li_tag)):
            return {"xmp_edited": True, "edit_source": "darktable XMP"}

    return {"xmp_edited": False, "edit_source": ""}


def detect_xmp_develop_edits(
    image_path: str,
    preferred_naming: str = "filename",
) -> dict[str, Any]:
    """Detects Lightroom (`crs:`) or darktable (`darktable:history`) develop edits in a sibling `.xmp` sidecar."""
    empty: dict[str, Any] = {"xmp_edited": False, "edit_source": ""}
    sidecar = find_existing_xmp_sidecar(image_path, preferred_naming=preferred_naming)
    if not sidecar:
        return empty

    lp = win_long_path(sidecar)
    try:
        with open(lp, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        logger.debug("Failed to read XMP sidecar %s: %s", sidecar, e)
        return empty

    if not raw or not raw.strip():
        return empty

    try:
        _reject_xxe(raw)
    except ValueError as e:
        logger.debug("Rejected unsafe XMP sidecar %s: %s", sidecar, e)
        return empty

    _begin_pi, xml_body, _end_pi = _strip_xpacket_wrappers(raw)
    if not xml_body:
        return empty

    try:
        root = ET.fromstring(xml_body)  # nosec B314
    except ET.ParseError as e:
        logger.debug("Malformed XMP XML in %s: %s", sidecar, e)
        return empty

    return _detect_xmp_develop_edits_from_root(root)


def read_xmp_metadata(
    image_path: str,
    preferred_naming: str = "filename",
    *,
    use_cache: bool = False,
) -> dict[str, Any]:
    """Reads `xmp:Rating`, `xmp:Label`, `dc:title`, `dc:description`, `Iptc4xmpCore:Location`, and develop edit flags from a sibling `.xmp` sidecar."""
    empty = {
        "rating": None,
        "label": "",
        "title": "",
        "description": "",
        "location": "",
        "creator": "",
        "rights": "",
        "usage_terms": "",
        "gps_lat": None,
        "gps_lon": None,
        "gps_alt": None,
        "sidecar_path": None,
        "xmp_edited": False,
        "edit_source": "",
    }
    sidecar = find_existing_xmp_sidecar(image_path, preferred_naming=preferred_naming)
    if not sidecar:
        return empty

    lp = win_long_path(sidecar)
    try:
        with open(lp, "rb") as fh:
            raw = fh.read()
    except OSError as e:
        logger.debug("Failed to read XMP metadata file %s: %s", sidecar, e)
        return empty

    if not raw or not raw.strip():
        return {**empty, "sidecar_path": sidecar}

    _reject_xxe(raw)
    _begin_pi, xml_body, _end_pi = _strip_xpacket_wrappers(raw)
    if not xml_body:
        return {**empty, "sidecar_path": sidecar}

    try:
        root = ET.fromstring(xml_body)  # nosec B314
    except ET.ParseError as e:
        logger.debug("Malformed XMP XML in %s: %s", sidecar, e)
        return {**empty, "sidecar_path": sidecar}

    meta = _extract_xmp_metadata_from_root(root)
    edit_info = _detect_xmp_develop_edits_from_root(root)
    return {**meta, **edit_info, "sidecar_path": sidecar}


def read_xmp_bundle(
    image_path: str,
    preferred_naming: str = "filename",
    *,
    sidecar_path: Optional[str] = None,
    sidecar_exists: bool = True,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Reads XMP tags, metadata, develop edit flags, and sidecar `st_mtime` in a single file & XML pass."""
    empty: dict[str, Any] = {
        "tags": [],
        "rating": None,
        "label": "",
        "title": "",
        "description": "",
        "location": "",
        "creator": "",
        "rights": "",
        "usage_terms": "",
        "gps_lat": None,
        "gps_lon": None,
        "gps_alt": None,
        "sidecar_path": None,
        "xmp_edited": False,
        "edit_source": "",
        "xmp_mtime": 0.0,
    }
    if not sidecar_exists:
        return empty

    if sidecar_path is not None:
        clean_sc = str(sidecar_path).strip()
        if not clean_sc:
            return empty
        if clean_sc.startswith("\\\\?\\"):
            clean_sc = clean_sc[4:]
        sidecar: Optional[str] = os.path.normpath(clean_sc)
    else:
        sidecar = find_existing_xmp_sidecar(image_path, preferred_naming=preferred_naming)

    if not sidecar:
        return empty

    lp = win_long_path(sidecar)
    try:
        with open(lp, "rb") as fh:
            st = os.fstat(fh.fileno())
            size = int(st.st_size)
            mtime = float(st.st_mtime)
            mtime_ns = int(st.st_mtime_ns)
            raw = fh.read()
    except OSError as e:
        logger.debug("Failed to read XMP bundle file %s: %s", sidecar, e)
        return empty

    if not raw or not raw.strip():
        if use_cache and size > 0 and mtime_ns > 0:
            try:
                cache = get_hash_cache()
                if cache is not None:
                    cache.set(sidecar, size, mtime_ns, XMP_TAGS_CACHE_ALGO, "[]")
            except Exception:
                pass
        return {**empty, "sidecar_path": sidecar, "xmp_mtime": mtime}

    try:
        _reject_xxe(raw)
    except ValueError as e:
        logger.debug("Rejected unsafe XMP sidecar %s: %s", sidecar, e)
        return {**empty, "sidecar_path": sidecar, "xmp_mtime": mtime}

    _begin_pi, xml_body, _end_pi = _strip_xpacket_wrappers(raw)
    if not xml_body:
        if use_cache and size > 0 and mtime_ns > 0:
            try:
                cache = get_hash_cache()
                if cache is not None:
                    cache.set(sidecar, size, mtime_ns, XMP_TAGS_CACHE_ALGO, "[]")
            except Exception:
                pass
        return {**empty, "sidecar_path": sidecar, "xmp_mtime": mtime}

    try:
        root = ET.fromstring(xml_body)  # nosec B314
    except ET.ParseError as e:
        logger.debug("Malformed XMP XML in %s: %s", sidecar, e)
        return {**empty, "sidecar_path": sidecar, "xmp_mtime": mtime}

    tags = _extract_xmp_tags_from_root(root)
    meta = _extract_xmp_metadata_from_root(root)
    edit_info = _detect_xmp_develop_edits_from_root(root)

    if use_cache and size > 0 and mtime_ns > 0:
        try:
            cache = get_hash_cache()
            if cache is not None:
                cache.set(sidecar, size, mtime_ns, XMP_TAGS_CACHE_ALGO, json.dumps(tags))
        except Exception:
            pass

    return {
        "tags": tags,
        "rating": meta["rating"],
        "label": meta["label"],
        "title": meta["title"],
        "description": meta["description"],
        "location": meta["location"],
        "creator": meta["creator"],
        "rights": meta["rights"],
        "usage_terms": meta["usage_terms"],
        "gps_lat": meta["gps_lat"],
        "gps_lon": meta["gps_lon"],
        "gps_alt": meta["gps_alt"],
        "sidecar_path": sidecar,
        "xmp_edited": bool(edit_info["xmp_edited"]),
        "edit_source": str(edit_info["edit_source"]),
        "xmp_mtime": mtime,
    }


def _extract_seq_first_text(root: ET.Element, prop_qname: str) -> str:
    """Extracts the first `<rdf:li>` text inside `<dc:creator><rdf:Seq>` (or direct text)."""
    li_tag = f"{{{NS_RDF}}}li"
    for prop in root.iter(prop_qname):
        for li in prop.iter(li_tag):
            if li.text and li.text.strip():
                return li.text.strip()
        if prop.text and prop.text.strip():
            return prop.text.strip()
    return ""


def _set_seq_single_text(root: ET.Element, default_desc: ET.Element, prop_qname: str, text: str) -> None:
    desc_tag = f"{{{NS_RDF}}}Description"
    for desc in root.iter(desc_tag):
        for existing in list(desc.findall(prop_qname)):
            desc.remove(existing)
    clean = _sanitize_xml_text(str(text or "")).strip()
    if not clean:
        return
    prop_el = ET.SubElement(default_desc, prop_qname)
    seq_el = ET.SubElement(prop_el, f"{{{NS_RDF}}}Seq")
    li_el = ET.SubElement(seq_el, f"{{{NS_RDF}}}li")
    li_el.text = clean


def _set_alt_text(root: ET.Element, default_desc: ET.Element, prop_qname: str, text: str) -> None:
    desc_tag = f"{{{NS_RDF}}}Description"
    for desc in root.iter(desc_tag):
        for existing in list(desc.findall(prop_qname)):
            desc.remove(existing)
    clean = str(text or "").strip()
    if not clean:
        return
    prop_el = ET.SubElement(default_desc, prop_qname)
    alt_el = ET.SubElement(prop_el, f"{{{NS_RDF}}}Alt")
    li_el = ET.SubElement(alt_el, f"{{{NS_RDF}}}li")
    li_el.set(f"{{{NS_XML}}}lang", "x-default")
    li_el.text = clean


def _replace_xmp_tags_in_root(
    root: ET.Element,
    desc_el: ET.Element,
    new_tags: list[str],
) -> list[str]:
    """Replaces `<dc:subject>` and `<lr:hierarchicalSubject>` bags in `root` while preserving all other nodes."""
    desc_tag = f"{{{NS_RDF}}}Description"
    dc_subj_q = f"{{{NS_DC}}}subject"
    lr_hier_q = f"{{{NS_LR}}}hierarchicalSubject"
    for d in root.iter(desc_tag):
        for q in (dc_subj_q, lr_hier_q):
            for child in list(d.findall(q)):
                d.remove(child)
            if q in d.attrib:
                del d.attrib[q]

    clean_tags = _clean_tag_list(new_tags)
    leaf_tags: list[str] = []
    seen_leaves: set[str] = set()
    for t in clean_tags:
        lf = _leaf_tag(t)
        if lf and lf.lower() not in seen_leaves:
            seen_leaves.add(lf.lower())
            leaf_tags.append(lf)

    if leaf_tags:
        dc_bag = _find_or_create_bag(root, desc_el, dc_subj_q)
        _merge_into_bag(dc_bag, leaf_tags)
    if clean_tags:
        lr_bag = _find_or_create_bag(root, desc_el, lr_hier_q)
        _merge_into_bag(lr_bag, clean_tags)
    return clean_tags


def write_xmp_metadata(
    image_path: str,
    rating: Any = _UNSET,
    label: Any = _UNSET,
    title: Any = _UNSET,
    description: Any = _UNSET,
    location: Any = _UNSET,
    naming: str = "filename",
    tags: Any = _UNSET,
    add_tags: Any = _UNSET,
    remove_tags: Any = _UNSET,
) -> dict[str, Any]:
    """Atomically updates XMP metadata fields on the `.xmp` sidecar while preserving all other nodes."""
    all_sidecars = find_all_existing_xmp_sidecars(image_path, preferred_naming=naming)
    xmp_path = all_sidecars[0] if all_sidecars else resolve_xmp_sidecar_path(image_path, naming=naming)
    alt_sidecars = all_sidecars[1:] if len(all_sidecars) > 1 else []

    with _get_xmp_write_lock(xmp_path):
        return _write_xmp_metadata_locked(
            xmp_path=xmp_path,
            alt_sidecars=alt_sidecars,
            rating=rating,
            label=label,
            title=title,
            description=description,
            location=location,
            tags=tags,
            add_tags=add_tags,
            remove_tags=remove_tags,
        )


def _write_xmp_metadata_locked(
    *,
    xmp_path: str,
    alt_sidecars: list[str],
    rating: Any = _UNSET,
    label: Any = _UNSET,
    title: Any = _UNSET,
    description: Any = _UNSET,
    location: Any = _UNSET,
    tags: Any = _UNSET,
    add_tags: Any = _UNSET,
    remove_tags: Any = _UNSET,
) -> dict[str, Any]:
    existing_bytes: Optional[bytes] = None
    backup_path: Optional[str] = None
    lp_xmp = win_long_path(xmp_path)
    if os.path.isfile(lp_xmp):
        with open(lp_xmp, "rb") as fh:
            existing_bytes = fh.read()

    begin_pi = _XPACKET_BEGIN_DEFAULT
    end_pi = _XPACKET_END_DEFAULT
    discovered_ns: dict[str, str] = {}

    if existing_bytes is not None and existing_bytes.strip():
        _reject_xxe(existing_bytes)
        begin_pi, xml_body, end_pi = _strip_xpacket_wrappers(existing_bytes)
        if xml_body:
            try:
                discovered_ns = _collect_namespaces(xml_body)
                root = ET.fromstring(xml_body)  # nosec B314
            except ET.ParseError:
                backup_path = _backup_corrupt_xmp(xmp_path, existing_bytes)
                begin_pi = _XPACKET_BEGIN_DEFAULT
                end_pi = _XPACKET_END_DEFAULT
                discovered_ns = {}
                existing_bytes = None
                root = ET.Element(f"{{{NS_X}}}xmpmeta")
                root.set(f"{{{NS_X}}}xmptk", APP_NAME)
        else:
            root = ET.Element(f"{{{NS_X}}}xmpmeta")
            root.set(f"{{{NS_X}}}xmptk", APP_NAME)
    else:
        root = ET.Element(f"{{{NS_X}}}xmpmeta")
        root.set(f"{{{NS_X}}}xmptk", APP_NAME)

    desc_el = _ensure_rdf_description(root)
    if existing_bytes is None or not existing_bytes.strip():
        creator_q = f"{{{NS_XMP}}}CreatorTool"
        if creator_q not in desc_el.attrib and desc_el.find(creator_q) is None:
            desc_el.set(creator_q, f"{APP_NAME} {APP_VERSION}")
    desc_tag = f"{{{NS_RDF}}}Description"
    rating_q = f"{{{NS_XMP}}}Rating"
    label_q = f"{{{NS_XMP}}}Label"

    if rating is not _UNSET:
        for d in root.iter(desc_tag):
            for child in list(d.findall(rating_q)):
                d.remove(child)
            if rating_q in d.attrib:
                del d.attrib[rating_q]
        if rating is not None:
            clamped_r = max(-1, min(5, int(rating)))
            desc_el.set(rating_q, str(clamped_r))

    if label is not _UNSET:
        for d in root.iter(desc_tag):
            for child in list(d.findall(label_q)):
                d.remove(child)
            if label_q in d.attrib:
                del d.attrib[label_q]
        clean_l = _normalize_xmp_label(label)
        if clean_l:
            desc_el.set(label_q, clean_l)
        _set_darktable_colorlabel(root, desc_el, clean_l)

    if title is not _UNSET:
        _set_alt_text(
            root,
            desc_el,
            f"{{{NS_DC}}}title",
            "" if title is None else _sanitize_xml_text(str(title)),
        )

    if description is not _UNSET:
        _set_alt_text(
            root,
            desc_el,
            f"{{{NS_DC}}}description",
            "" if description is None else _sanitize_xml_text(str(description)),
        )

    if location is not _UNSET:
        loc_q = f"{{{NS_IPTC_CORE}}}Location"
        for d in root.iter(desc_tag):
            for child in list(d.findall(loc_q)):
                d.remove(child)
            if loc_q in d.attrib:
                del d.attrib[loc_q]
        clean_loc = "" if location is None else _sanitize_xml_text(str(location)).strip()
        if clean_loc:
            desc_el.set(loc_q, clean_loc)

    final_tags: Optional[list[str]] = None
    if tags is not _UNSET:
        final_tags = _replace_xmp_tags_in_root(
            root, desc_el, list(tags) if isinstance(tags, (list, tuple, set)) else []
        )
    elif add_tags is not _UNSET or remove_tags is not _UNSET:
        cur_tags = parse_xmp_tags_from_bytes(existing_bytes) if existing_bytes else []
        rem_raw = list(remove_tags) if (remove_tags is not _UNSET and isinstance(remove_tags, (list, tuple, set))) else []
        rem_keys: set[str] = set()
        for rt in rem_raw:
            s_rt = str(rt or "").strip()
            if s_rt:
                rem_keys.add(s_rt.lower())
                rem_keys.add(_leaf_tag(s_rt).lower())
        kept: list[str] = []
        seen_low: set[str] = set()
        for t in cur_tags:
            if t.lower() in rem_keys or _leaf_tag(t).lower() in rem_keys:
                continue
            if t.lower() not in seen_low:
                seen_low.add(t.lower())
                kept.append(t)
        add_raw = list(add_tags) if (add_tags is not _UNSET and isinstance(add_tags, (list, tuple, set))) else []
        for at in _clean_tag_list(add_raw):
            if at.lower() not in seen_low and _leaf_tag(at).lower() not in seen_low:
                seen_low.add(at.lower())
                kept.append(at)
        final_tags = _replace_xmp_tags_in_root(root, desc_el, kept)

    final_meta = _extract_xmp_metadata_from_root(root)

    with _NS_LOCK:
        _register_namespaces_locked(discovered_ns)
        try:
            ET.indent(root, space=" ")
        except AttributeError:
            pass
        serialized = ET.tostring(root, encoding="utf-8")

    new_bytes = (
        begin_pi.encode("utf-8")
        + b"\n"
        + serialized
        + b"\n"
        + end_pi.encode("utf-8")
        + b"\n"
    )
    _atomic_write_xmp_bytes(xmp_path, new_bytes)

    result: dict[str, Any] = {
        "sidecar_path": xmp_path,
        "created": existing_bytes is None,
        "rating": final_meta["rating"],
        "label": final_meta["label"],
        "title": final_meta["title"],
        "description": final_meta["description"],
        "tags": final_tags if final_tags is not None else parse_xmp_tags_from_bytes(new_bytes),
    }
    if backup_path:
        result["backup_path"] = backup_path
    if alt_sidecars:
        result["alternate_sidecars"] = alt_sidecars
    return result


_EXIF_GPS_QNAMES: tuple[str, ...] = (
    f"{{{NS_EXIF}}}GPSVersionID",
    f"{{{NS_EXIF}}}GPSLatitude",
    f"{{{NS_EXIF}}}GPSLongitude",
    f"{{{NS_EXIF}}}GPSLatitudeRef",
    f"{{{NS_EXIF}}}GPSLongitudeRef",
    f"{{{NS_EXIF}}}GPSAltitude",
    f"{{{NS_EXIF}}}GPSAltitudeRef",
)


def write_xmp_gps(
    image_path: str,
    gps_lat: Optional[float],
    gps_lon: Optional[float],
    preferred_naming: str = "filename",
    clear: bool = False,
    gps_alt: Optional[float] = None,
) -> dict[str, Any]:
    """Atomically writes or clears standard Adobe/darktable `exif:GPS*` coordinates (and optional altitude) in `.xmp` sidecar.

    Preserves all existing XMP tags, ratings, color labels, `darktable:history`, and `crs:` develop edits.
    """
    lat_f: Optional[float] = None
    lon_f: Optional[float] = None
    alt_f: Optional[float] = None
    alt_str = ""
    alt_ref = ""
    if not clear:
        if gps_lat is None or gps_lon is None:
            raise ValueError("Both gps_lat and gps_lon are required when clear=False.")
        # Validate coordinates early before touching disk
        lat_str = format_xmp_gps_coord(gps_lat, is_lat=True)
        lon_str = format_xmp_gps_coord(gps_lon, is_lat=False)
        lat_f = float(gps_lat)
        lon_f = float(gps_lon)
        lat_ref = "N" if lat_f >= 0.0 else "S"
        lon_ref = "E" if lon_f >= 0.0 else "W"
        if gps_alt is not None and not isinstance(gps_alt, bool):
            try:
                cand_alt = float(gps_alt)
                if math.isfinite(cand_alt) and -1000.0 <= cand_alt <= 15000.0:
                    alt_f = round(cand_alt, 2)
                    alt_str = f"{int(round(abs(cand_alt) * 10))}/10"
                    alt_ref = "0" if cand_alt >= 0.0 else "1"
            except (TypeError, ValueError):
                alt_f = None
    else:
        lat_str = ""
        lon_str = ""
        lat_ref = ""
        lon_ref = ""

    all_sidecars = find_all_existing_xmp_sidecars(image_path, preferred_naming=preferred_naming)
    if clear and not all_sidecars:
        return {
            "ok": True,
            "sidecar_path": "",
            "gps_lat": None,
            "gps_lon": None,
            "gps_alt": None,
            "cleared": True,
        }

    xmp_path = (
        all_sidecars[0]
        if all_sidecars
        else resolve_xmp_sidecar_path(image_path, naming=preferred_naming)
    )

    with _get_xmp_write_lock(xmp_path):
        existing_bytes: Optional[bytes] = None
        lp_xmp = win_long_path(xmp_path)
        if os.path.isfile(lp_xmp):
            with open(lp_xmp, "rb") as fh:
                existing_bytes = fh.read()
        elif clear:
            return {
                "ok": True,
                "sidecar_path": "",
                "gps_lat": None,
                "gps_lon": None,
                "gps_alt": None,
                "cleared": True,
            }

        begin_pi = _XPACKET_BEGIN_DEFAULT
        end_pi = _XPACKET_END_DEFAULT
        discovered_ns: dict[str, str] = {}

        if existing_bytes is not None and existing_bytes.strip():
            _reject_xxe(existing_bytes)
            begin_pi, xml_body, end_pi = _strip_xpacket_wrappers(existing_bytes)
            if xml_body:
                try:
                    discovered_ns = _collect_namespaces(xml_body)
                    root = ET.fromstring(xml_body)  # nosec B314
                except ET.ParseError:
                    _backup_corrupt_xmp(xmp_path, existing_bytes)
                    begin_pi = _XPACKET_BEGIN_DEFAULT
                    end_pi = _XPACKET_END_DEFAULT
                    discovered_ns = {}
                    existing_bytes = None
                    root = ET.Element(f"{{{NS_X}}}xmpmeta")
                    root.set(f"{{{NS_X}}}xmptk", APP_NAME)
            else:
                root = ET.Element(f"{{{NS_X}}}xmpmeta")
                root.set(f"{{{NS_X}}}xmptk", APP_NAME)
        else:
            root = ET.Element(f"{{{NS_X}}}xmpmeta")
            root.set(f"{{{NS_X}}}xmptk", APP_NAME)

        desc_el = _ensure_rdf_description(root)
        if existing_bytes is None or not existing_bytes.strip():
            creator_q = f"{{{NS_XMP}}}CreatorTool"
            if creator_q not in desc_el.attrib and desc_el.find(creator_q) is None:
                desc_el.set(creator_q, f"{APP_NAME} {APP_VERSION}")

        desc_tag = f"{{{NS_RDF}}}Description"
        for d in root.iter(desc_tag):
            for q in _EXIF_GPS_QNAMES:
                for child in list(d.findall(q)):
                    d.remove(child)
                if q in d.attrib:
                    del d.attrib[q]

        if not clear:
            desc_el.set(f"{{{NS_EXIF}}}GPSVersionID", "2.2.0.0")
            desc_el.set(f"{{{NS_EXIF}}}GPSLatitude", lat_str)
            desc_el.set(f"{{{NS_EXIF}}}GPSLongitude", lon_str)
            desc_el.set(f"{{{NS_EXIF}}}GPSLatitudeRef", lat_ref)
            desc_el.set(f"{{{NS_EXIF}}}GPSLongitudeRef", lon_ref)
            if alt_f is not None and alt_str:
                desc_el.set(f"{{{NS_EXIF}}}GPSAltitude", alt_str)
                desc_el.set(f"{{{NS_EXIF}}}GPSAltitudeRef", alt_ref)

        with _NS_LOCK:
            _register_namespaces_locked(discovered_ns)
            try:
                ET.indent(root, space=" ")
            except AttributeError:
                pass
            serialized = ET.tostring(root, encoding="utf-8")

        new_bytes = (
            begin_pi.encode("utf-8")
            + b"\n"
            + serialized
            + b"\n"
            + end_pi.encode("utf-8")
            + b"\n"
        )
        _atomic_write_xmp_bytes(xmp_path, new_bytes)

    return {
        "ok": True,
        "sidecar_path": xmp_path,
        "gps_lat": None if clear else lat_f,
        "gps_lon": None if clear else lon_f,
        "gps_alt": None if clear else alt_f,
        "cleared": bool(clear),
    }


def write_xmp_template_fields(
    image_path: str,
    *,
    creator: Optional[str] = None,
    rights: Optional[str] = None,
    usage_terms: Optional[str] = None,
    location: Optional[str] = None,
    tags: Optional[list[str]] = None,
    preferred_naming: str = "filename",
    overwrite_existing: bool = False,
) -> dict[str, Any]:
    """Non-destructively merges IPTC/XMP copyright & template fields into `.xmp` sidecar (v9.18.0).

    - Preserves `darktable:history`, `crs:*`, `xmp:Rating`, `xmp:Label`, `exif:GPS*`, and existing tags.
    - When `overwrite_existing=False` (default), only populates empty `creator`, `rights`,
      `usage_terms`, and `location` fields, while unioning `tags` with existing tags.
    """
    clean_creator = _sanitize_xml_text(str(creator or "")).strip()
    clean_rights = _sanitize_xml_text(str(rights or "")).strip()
    clean_usage = _sanitize_xml_text(str(usage_terms or "")).strip()
    clean_location = _sanitize_xml_text(str(location or "")).strip()
    clean_tags: list[str] = []
    if isinstance(tags, (list, tuple)):
        seen_t: set[str] = set()
        for raw_t in tags:
            t_str = _sanitize_xml_text(str(raw_t or "")).strip()
            if t_str and t_str not in seen_t:
                seen_t.add(t_str)
                clean_tags.append(t_str)

    all_sidecars = find_all_existing_xmp_sidecars(image_path, preferred_naming=preferred_naming)
    xmp_path = (
        all_sidecars[0]
        if all_sidecars
        else resolve_xmp_sidecar_path(image_path, naming=preferred_naming)
    )

    fields_applied: list[str] = []
    with _get_xmp_write_lock(xmp_path):
        existing_bytes: Optional[bytes] = None
        lp_xmp = win_long_path(xmp_path)
        if os.path.isfile(lp_xmp):
            with open(lp_xmp, "rb") as fh:
                existing_bytes = fh.read()

        begin_pi = _XPACKET_BEGIN_DEFAULT
        end_pi = _XPACKET_END_DEFAULT
        discovered_ns: dict[str, str] = {}

        if existing_bytes is not None and existing_bytes.strip():
            _reject_xxe(existing_bytes)
            begin_pi, xml_body, end_pi = _strip_xpacket_wrappers(existing_bytes)
            if xml_body:
                try:
                    discovered_ns = _collect_namespaces(xml_body)
                    root = ET.fromstring(xml_body)  # nosec B314
                except ET.ParseError:
                    _backup_corrupt_xmp(xmp_path, existing_bytes)
                    begin_pi = _XPACKET_BEGIN_DEFAULT
                    end_pi = _XPACKET_END_DEFAULT
                    discovered_ns = {}
                    existing_bytes = None
                    root = ET.Element(f"{{{NS_X}}}xmpmeta")
                    root.set(f"{{{NS_X}}}xmptk", APP_NAME)
            else:
                root = ET.Element(f"{{{NS_X}}}xmpmeta")
                root.set(f"{{{NS_X}}}xmptk", APP_NAME)
        else:
            root = ET.Element(f"{{{NS_X}}}xmpmeta")
            root.set(f"{{{NS_X}}}xmptk", APP_NAME)

        desc_el = _ensure_rdf_description(root)
        if existing_bytes is None or not existing_bytes.strip():
            creator_tool_q = f"{{{NS_XMP}}}CreatorTool"
            if creator_tool_q not in desc_el.attrib and desc_el.find(creator_tool_q) is None:
                desc_el.set(creator_tool_q, f"{APP_NAME} {APP_VERSION}")

        existing_meta = _extract_xmp_metadata_from_root(root)

        if clean_creator and (overwrite_existing or not existing_meta.get("creator")):
            _set_seq_single_text(root, desc_el, f"{{{NS_DC}}}creator", clean_creator)
            fields_applied.append("creator")

        if clean_rights and (overwrite_existing or not existing_meta.get("rights")):
            _set_alt_text(root, desc_el, f"{{{NS_DC}}}rights", clean_rights)
            fields_applied.append("rights")

        if clean_usage and (overwrite_existing or not existing_meta.get("usage_terms")):
            _set_alt_text(root, desc_el, f"{{{NS_XMP_RIGHTS}}}UsageTerms", clean_usage)
            fields_applied.append("usage_terms")

        if clean_location and (overwrite_existing or not existing_meta.get("location")):
            loc_q = f"{{{NS_IPTC_CORE}}}Location"
            for d in root.iter(f"{{{NS_RDF}}}Description"):
                for child in list(d.findall(loc_q)):
                    d.remove(child)
                if loc_q in d.attrib:
                    del d.attrib[loc_q]
            desc_el.set(loc_q, clean_location)
            fields_applied.append("location")

        merged_tags = _extract_xmp_tags_from_root(root)
        if clean_tags:
            existing_set = set(merged_tags)
            added_any = False
            for t in clean_tags:
                if t not in existing_set:
                    merged_tags.append(t)
                    existing_set.add(t)
                    added_any = True
            if added_any:
                _replace_xmp_tags_in_root(root, desc_el, merged_tags)
                fields_applied.append("tags")

        with _NS_LOCK:
            _register_namespaces_locked(discovered_ns)
            try:
                ET.indent(root, space=" ")
            except AttributeError:
                pass
            serialized = ET.tostring(root, encoding="utf-8")

        new_bytes = (
            begin_pi.encode("utf-8")
            + b"\n"
            + serialized
            + b"\n"
            + end_pi.encode("utf-8")
            + b"\n"
        )
        _atomic_write_xmp_bytes(xmp_path, new_bytes)

    return {
        "ok": True,
        "sidecar_path": xmp_path,
        "fields_applied": fields_applied,
        "tags": merged_tags,
    }


def detect_xmp_conflict(
    image_path: str,
    db_rating: int = 0,
    db_label: str = "",
    db_tags: Optional[list[str]] = None,
    preferred_naming: str = "filename",
) -> dict[str, Any]:
    """Detects metadata drift between `library.db` values and an on-disk `.xmp` sidecar.

    Compares normalized `rating` (int, including `-1`), `label` (lowercase color label),
    and `tags` (case-insensitive sorted set). Returns `has_conflict: False` when no
    sidecar exists on disk.
    """
    sidecar_path = find_existing_xmp_sidecar(image_path, preferred_naming=preferred_naming)
    if not sidecar_path:
        return {
            "has_conflict": False,
            "path": image_path,
            "sidecar_path": None,
            "diffs": [],
        }

    xmp_meta = read_xmp_metadata(
        image_path,
        use_cache=False,
        preferred_naming=preferred_naming,
    )
    xmp_tags_raw = read_xmp_tags(
        image_path,
        use_cache=False,
        preferred_naming=preferred_naming,
    )

    try:
        norm_db_rating = 0 if db_rating is None else int(db_rating)
    except (TypeError, ValueError):
        norm_db_rating = 0

    raw_xmp_rating = xmp_meta.get("rating")
    try:
        norm_xmp_rating = 0 if raw_xmp_rating is None else int(raw_xmp_rating)
    except (TypeError, ValueError):
        norm_xmp_rating = 0

    norm_db_label = str(db_label or "").strip().lower()
    norm_xmp_label = str(xmp_meta.get("label") or "").strip().lower()

    norm_db_tags = sorted(
        {str(t).strip().lower() for t in (db_tags or []) if isinstance(t, str) and str(t).strip()}
    )
    norm_xmp_tags = sorted(
        {str(t).strip().lower() for t in (xmp_tags_raw or []) if isinstance(t, str) and str(t).strip()}
    )

    diffs: list[dict[str, Any]] = []
    if norm_db_rating != norm_xmp_rating:
        diffs.append(
            {
                "field": "rating",
                "db_value": norm_db_rating,
                "xmp_value": norm_xmp_rating,
            }
        )
    if norm_db_label != norm_xmp_label:
        diffs.append(
            {
                "field": "label",
                "db_value": norm_db_label,
                "xmp_value": norm_xmp_label,
            }
        )
    if norm_db_tags != norm_xmp_tags:
        diffs.append(
            {
                "field": "tags",
                "db_value": norm_db_tags,
                "xmp_value": norm_xmp_tags,
            }
        )

    return {
        "has_conflict": bool(diffs),
        "path": image_path,
        "sidecar_path": sidecar_path,
        "db_rating": norm_db_rating,
        "db_label": norm_db_label,
        "db_tags": norm_db_tags,
        "xmp_rating": norm_xmp_rating,
        "xmp_label": norm_xmp_label,
        "xmp_tags": norm_xmp_tags,
        "diffs": diffs,
        "xmp": {
            "rating": norm_xmp_rating,
            "label": norm_xmp_label,
            "tags": norm_xmp_tags,
        },
        "db": {
            "rating": norm_db_rating,
            "label": norm_db_label,
            "tags": norm_db_tags,
        },
    }


__all__ = [
    "NS_CRS",
    "NS_DARKTABLE",
    "NS_EXIF",
    "NS_XML",
    "NS_XMP",
    "VALID_XMP_LABELS",
    "XMP_TAGS_CACHE_ALGO",
    "cleanup_stale_xmp_temps",
    "detect_xmp_conflict",
    "detect_xmp_develop_edits",
    "find_all_existing_xmp_sidecars",
    "find_existing_xmp_sidecar",
    "format_xmp_gps_coord",
    "merge_tags_into_xmp_bytes",
    "normalize_xmp_naming",
    "parse_xmp_gps_coord",
    "parse_xmp_tags_from_bytes",
    "read_xmp_bundle",
    "read_xmp_metadata",
    "read_xmp_tags",
    "resolve_xmp_sidecar_path",
    "write_xmp_gps",
    "write_xmp_metadata",
    "write_xmp_tags_atomic",
]
