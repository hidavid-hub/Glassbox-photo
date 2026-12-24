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

import io
import json
import logging
import os
import re
import threading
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
_UNSET: Any = object()

_DEFAULT_NAMESPACES: dict[str, str] = {
    "x": NS_X,
    "rdf": NS_RDF,
    "dc": NS_DC,
    "lr": NS_LR,
    "xmp": NS_XMP,
    "Iptc4xmpCore": NS_IPTC_CORE,
}

_XPACKET_BEGIN_DEFAULT = '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
_XPACKET_END_DEFAULT = '<?xpacket end="w"?>'

_XPACKET_BEGIN_RE = re.compile(rb"^\s*(<\?xpacket\s+begin=.*?\?>)", re.DOTALL | re.IGNORECASE)
_XPACKET_END_RE = re.compile(rb"(<\?xpacket\s+end=.*?\?>)\s*$", re.DOTALL | re.IGNORECASE)
_XML_DECL_RE = re.compile(rb"^\s*<\?xml\s+.*?\?>\s*", re.DOTALL | re.IGNORECASE)

_NS_LOCK = threading.Lock()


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


def find_existing_xmp_sidecar(
    image_path: str,
    preferred_naming: str = "filename",
) -> Optional[str]:
    """Finds an existing `.xmp` sidecar, checking preferred naming first and fallback second."""
    if not isinstance(image_path, str) or not image_path.strip():
        return None
    pref = normalize_xmp_naming(preferred_naming)
    fallback = "stem" if pref == "filename" else "filename"
    for mode in (pref, fallback):
        cand = resolve_xmp_sidecar_path(image_path, naming=mode)
        try:
            if os.path.isfile(win_long_path(cand)):
                return cand
        except OSError:
            continue
    return None


def _reject_xxe(raw: bytes) -> None:
    """Rejects XML containing DOCTYPE or ENTITY declarations to prevent XXE/Billion-Laughs."""
    lower = raw.lower()
    if b"<!doctype" in lower or b"<!entity" in lower:
        raise ValueError("Refusing to parse XMP containing DOCTYPE or ENTITY declarations.")


def _strip_xpacket_wrappers(raw: bytes) -> tuple[str, bytes, str]:
    """Extracts leading/trailing `<?xpacket ...?>` PIs and returns `(begin_pi, xml_body, end_pi)`."""
    body = raw
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:]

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
    seen: set[str] = set()
    for raw in tags or []:
        if not isinstance(raw, str):
            continue
        t = raw.strip()
        if not t or t in seen:
            continue
        seen.add(t)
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
    to avoid creating duplicate conflicting sidecars.
    """
    clean_tags = _clean_tag_list(tags)
    existing_sidecar = find_existing_xmp_sidecar(image_path, preferred_naming=naming)
    xmp_path = existing_sidecar or resolve_xmp_sidecar_path(image_path, naming=naming)

    existing_bytes: Optional[bytes] = None
    lp_xmp = win_long_path(xmp_path)
    if os.path.isfile(lp_xmp):
        with open(lp_xmp, "rb") as fh:
            existing_bytes = fh.read()

    new_bytes = merge_tags_into_xmp_bytes(existing_bytes, clean_tags)

    parent_dir = os.path.dirname(xmp_path)
    if parent_dir:
        os.makedirs(win_long_path(parent_dir), exist_ok=True)

    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
    lp_tmp = win_long_path(tmp_path)
    try:
        with open(lp_tmp, "wb") as fh:
            fh.write(new_bytes)
        os.replace(lp_tmp, lp_xmp)
    except Exception:
        try:
            if os.path.exists(lp_tmp):
                os.remove(lp_tmp)
        except OSError:
            pass
        raise

    return {
        "xmp_path": xmp_path,
        "created": existing_bytes is None,
        "tags_written": clean_tags,
        "bytes_written": len(new_bytes),
    }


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


def _extract_xmp_metadata_from_root(root: ET.Element) -> dict[str, Any]:
    desc_tag = f"{{{NS_RDF}}}Description"
    rating_q = f"{{{NS_XMP}}}Rating"
    label_q = f"{{{NS_XMP}}}Label"
    loc_q = f"{{{NS_IPTC_CORE}}}Location"

    rating_val: Optional[int] = None
    label_val: str = ""
    location_val: str = ""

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
                label_val = str(raw_l).strip()
        if not location_val:
            raw_loc = desc.get(loc_q)
            if raw_loc is None:
                loc_el = desc.find(loc_q)
                if loc_el is not None and loc_el.text is not None:
                    raw_loc = loc_el.text
            if raw_loc is not None and str(raw_loc).strip():
                location_val = str(raw_loc).strip()

    title_val = _extract_alt_text(root, f"{{{NS_DC}}}title")
    desc_val = _extract_alt_text(root, f"{{{NS_DC}}}description")
    return {
        "rating": rating_val,
        "label": label_val,
        "title": title_val,
        "description": desc_val,
        "location": location_val,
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
) -> dict[str, Any]:
    """Reads `xmp:Rating`, `xmp:Label`, `dc:title`, `dc:description`, `Iptc4xmpCore:Location`, and develop edit flags from a sibling `.xmp` sidecar."""
    empty = {
        "rating": None,
        "label": "",
        "title": "",
        "description": "",
        "location": "",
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
        "sidecar_path": sidecar,
        "xmp_edited": bool(edit_info["xmp_edited"]),
        "edit_source": str(edit_info["edit_source"]),
        "xmp_mtime": mtime,
    }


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
    existing_sidecar = find_existing_xmp_sidecar(image_path, preferred_naming=naming)
    xmp_path = existing_sidecar or resolve_xmp_sidecar_path(image_path, naming=naming)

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

    if title is not _UNSET:
        _set_alt_text(root, desc_el, f"{{{NS_DC}}}title", "" if title is None else str(title))

    if description is not _UNSET:
        _set_alt_text(
            root,
            desc_el,
            f"{{{NS_DC}}}description",
            "" if description is None else str(description),
        )

    if location is not _UNSET:
        loc_q = f"{{{NS_IPTC_CORE}}}Location"
        for d in root.iter(desc_tag):
            for child in list(d.findall(loc_q)):
                d.remove(child)
            if loc_q in d.attrib:
                del d.attrib[loc_q]
        clean_loc = "" if location is None else str(location).strip()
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

    parent_dir = os.path.dirname(xmp_path)
    if parent_dir:
        os.makedirs(win_long_path(parent_dir), exist_ok=True)

    tmp_path = f"{xmp_path}.{uuid.uuid4().hex[:8]}.tmp"
    lp_tmp = win_long_path(tmp_path)
    try:
        with open(lp_tmp, "wb") as fh:
            fh.write(new_bytes)
        os.replace(lp_tmp, lp_xmp)
    except Exception:
        try:
            if os.path.exists(lp_tmp):
                os.remove(lp_tmp)
        except OSError:
            pass
        raise

    return {
        "sidecar_path": xmp_path,
        "created": existing_bytes is None,
        "rating": final_meta["rating"],
        "label": final_meta["label"],
        "title": final_meta["title"],
        "description": final_meta["description"],
        "tags": final_tags if final_tags is not None else parse_xmp_tags_from_bytes(new_bytes),
    }


__all__ = [
    "NS_CRS",
    "NS_DARKTABLE",
    "NS_XML",
    "NS_XMP",
    "VALID_XMP_LABELS",
    "XMP_TAGS_CACHE_ALGO",
    "detect_xmp_develop_edits",
    "find_existing_xmp_sidecar",
    "merge_tags_into_xmp_bytes",
    "normalize_xmp_naming",
    "parse_xmp_tags_from_bytes",
    "read_xmp_bundle",
    "read_xmp_metadata",
    "read_xmp_tags",
    "resolve_xmp_sidecar_path",
    "write_xmp_metadata",
    "write_xmp_tags_atomic",
]
