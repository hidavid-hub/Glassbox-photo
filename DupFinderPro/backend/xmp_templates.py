"""XMP/IPTC Metadata Template & Copyright Preset Store (v9.18.0).

Stores reusable metadata templates (creator, copyright rights, usage terms,
default location, and base hierarchical tags) in `~/.GlassBoxPhoto/xmp_templates.json`
and applies them non-destructively to `.xmp` sidecars.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Optional

from backend.xmp_writer import normalize_xmp_naming, write_xmp_template_fields
from config import APP_DIR
from utils.helpers import win_long_path

logger = logging.getLogger(__name__)

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
MAX_TEMPLATES = 100


def _clean_text(val: Any, max_len: int = 500) -> str:
    if val is None:
        return ""
    s = _CTRL_RE.sub("", str(val)).strip()
    return s[:max_len]


def _clean_tags(raw_tags: Any) -> list[str]:
    if not isinstance(raw_tags, (list, tuple)):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for t in raw_tags:
        ct = _clean_text(t, max_len=120)
        if ct and ct not in seen:
            seen.add(ct)
            out.append(ct)
    return out[:64]


def _normalize_template(raw: dict[str, Any]) -> dict[str, Any]:
    tid = _clean_text(raw.get("id"), max_len=64) or f"tpl_{uuid.uuid4().hex[:10]}"
    name = _clean_text(raw.get("name"), max_len=120)
    if not name:
        raise ValueError("Template name is required.")
    return {
        "id": tid,
        "name": name,
        "creator": _clean_text(raw.get("creator"), max_len=200),
        "rights": _clean_text(raw.get("rights"), max_len=300),
        "usage_terms": _clean_text(raw.get("usage_terms"), max_len=400),
        "location": _clean_text(raw.get("location"), max_len=200),
        "tags": _clean_tags(raw.get("tags")),
        "overwrite_existing": bool(raw.get("overwrite_existing", False)),
        "updated_at": float(raw.get("updated_at") or time.time()),
    }


class XmpTemplateStore:
    """Thread-safe, atomic JSON persistence for reusable XMP/IPTC metadata templates."""

    def __init__(self, file_path: Optional[str] = None) -> None:
        self.file_path: str = os.path.normpath(
            str(file_path or os.path.join(APP_DIR, "xmp_templates.json"))
        )
        self._lock = threading.RLock()

    def _load_unlocked(self) -> list[dict[str, Any]]:
        lp = win_long_path(self.file_path)
        if not os.path.isfile(lp):
            return []
        try:
            with open(lp, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to read XMP templates from %s: %s", self.file_path, exc)
            return []
        raw_list = data.get("templates") if isinstance(data, dict) else data
        if not isinstance(raw_list, list):
            return []
        out: list[dict[str, Any]] = []
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            try:
                out.append(_normalize_template(entry))
            except ValueError:
                continue
        return out

    def _save_unlocked(self, templates: list[dict[str, Any]]) -> None:
        parent = os.path.dirname(self.file_path) or "."
        os.makedirs(win_long_path(parent), exist_ok=True)
        tmp_path = os.path.join(
            parent, f".xmp_templates_{uuid.uuid4().hex[:8]}.tmp"
        )
        payload = {"version": 1, "templates": templates}
        with open(win_long_path(tmp_path), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(win_long_path(tmp_path), win_long_path(self.file_path))

    def list_templates(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load_unlocked())

    def get_template(self, template_id: str) -> Optional[dict[str, Any]]:
        tid = _clean_text(template_id, max_len=64)
        if not tid:
            return None
        with self._lock:
            for tpl in self._load_unlocked():
                if tpl["id"] == tid:
                    return dict(tpl)
        return None

    def upsert_template(self, raw: dict[str, Any]) -> dict[str, Any]:
        norm = _normalize_template({**raw, "updated_at": time.time()})
        with self._lock:
            templates = self._load_unlocked()
            updated = False
            for idx, existing in enumerate(templates):
                if existing["id"] == norm["id"]:
                    templates[idx] = norm
                    updated = True
                    break
            if not updated:
                if len(templates) >= MAX_TEMPLATES:
                    raise ValueError(f"Maximum of {MAX_TEMPLATES} templates reached.")
                templates.append(norm)
            self._save_unlocked(templates)
        return norm

    def delete_template(self, template_id: str) -> bool:
        tid = _clean_text(template_id, max_len=64)
        if not tid:
            return False
        with self._lock:
            templates = self._load_unlocked()
            filtered = [t for t in templates if t["id"] != tid]
            if len(filtered) == len(templates):
                return False
            self._save_unlocked(filtered)
            return True

    def apply_template_to_paths(
        self,
        template: dict[str, Any],
        paths: list[str],
        *,
        preferred_naming: str = "filename",
        overwrite_existing: Optional[bool] = None,
    ) -> dict[str, Any]:
        naming = normalize_xmp_naming(preferred_naming)
        eff_overwrite = (
            bool(overwrite_existing)
            if overwrite_existing is not None
            else bool(template.get("overwrite_existing", False))
        )
        updated = 0
        errors: list[str] = []
        sidecars: list[str] = []

        for p in paths:
            p_str = str(p or "").strip()
            if not p_str:
                continue
            try:
                res = write_xmp_template_fields(
                    p_str,
                    creator=template.get("creator"),
                    rights=template.get("rights"),
                    usage_terms=template.get("usage_terms"),
                    location=template.get("location"),
                    tags=template.get("tags"),
                    preferred_naming=naming,
                    overwrite_existing=eff_overwrite,
                )
                if res.get("sidecar_path"):
                    sidecars.append(str(res["sidecar_path"]))
                updated += 1
            except Exception as exc:
                errors.append(f"{os.path.basename(p_str)}: {exc}")

        return {
            "ok": True,
            "updated": updated,
            "sidecars": sidecars,
            "errors": errors,
        }


__all__ = ["MAX_TEMPLATES", "XmpTemplateStore"]
