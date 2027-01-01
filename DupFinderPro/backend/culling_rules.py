"""Declarative Visual Culling Rule Engine & Store (v9.23.0).

Invariants:
- ZERO `eval()`, `exec()`, or arbitrary expression parsing — strictly whitelisted
  fields, operators, and actions validated before evaluation or persistence.
- Read-only Dry-Run evaluation (`evaluate_culling_rule`) never mutates files or DB.
- Built-in safety guards automatically protect `is_protected` reference folders,
  developed masters (`protect_edited=True`), and `★ Winners` (`protect_winners=True`)
  against destructive reject actions.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from typing import Any, Mapping, Optional, Sequence
import uuid

from config import APP_DIR

CULLING_RULES_FILE = os.path.join(APP_DIR, "culling_rules.json")

MAX_CONDITIONS_PER_RULE = 16
MAX_ACTIONS_PER_RULE = 6
MAX_SAVED_RULES = 100

BOOL_FIELDS: frozenset[str] = frozenset(
    {
        "is_blink",
        "any_smile",
        "any_eye_contact",
        "has_gps",
        "has_develop_edits",
        "is_stack_loser",
        "is_winner",
        "has_ocr_text",
    }
)

NUMERIC_FIELDS: frozenset[str] = frozenset(
    {
        "sharpness",
        "quality_score",
        "aesthetic_score",
        "taste_score",
        "xmp_rating",
        "size",
    }
)

STRING_FIELDS: frozenset[str] = frozenset(
    {
        "clutter_type",
        "exposure_status",
        "xmp_label",
        "camera",
        "lens",
        "media_type",
        "ocr_text",
    }
)

VALID_FIELDS: frozenset[str] = BOOL_FIELDS | NUMERIC_FIELDS | STRING_FIELDS
VALID_OPS: frozenset[str] = frozenset({"eq", "neq", "lt", "lte", "gt", "gte", "contains", "in"})
VALID_ACTION_TYPES: frozenset[str] = frozenset(
    {"mark_reject", "mark_winner", "set_rating", "set_label", "add_tag", "queue_darktable", "export_preset"}
)
VALID_EXPORT_PRESETS: frozenset[str] = frozenset(
    {"web_2048_no_gps", "web_webp_compact", "client_preview_watermark", "print_full_srgb"}
)
VALID_LABELS: frozenset[str] = frozenset({"", "Red", "Yellow", "Green", "Blue", "Purple"})
_LABEL_CANON: dict[str, str] = {lbl.lower(): lbl for lbl in VALID_LABELS}

_SAFE_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

STARTER_CULLING_PRESETS: tuple[dict[str, Any], ...] = (
    {
        "id": "preset-reject-closed-eyes-blurry",
        "name": "Reject Closed Eyes or Very Blurry",
        "description": "Flags portraits with closed eyes or sharpness below 25 as Rejected + Red (protects developed edits & winners).",
        "match": "any",
        "protect_edited": True,
        "protect_winners": True,
        "builtin": True,
        "conditions": [
            {"field": "is_blink", "op": "eq", "value": True},
            {"field": "sharpness", "op": "lt", "value": 25.0},
        ],
        "actions": [
            {"type": "mark_reject"},
            {"type": "set_label", "value": "Red"},
        ],
    },
    {
        "id": "preset-queue-5star-green-dt",
        "name": "Queue 5★ Green Keepers to darktable",
        "description": "Collects 5-star Green photos ready for darktable editing.",
        "match": "all",
        "protect_edited": False,
        "protect_winners": False,
        "builtin": True,
        "conditions": [
            {"field": "xmp_rating", "op": "gte", "value": 5},
            {"field": "xmp_label", "op": "eq", "value": "Green"},
        ],
        "actions": [
            {"type": "queue_darktable"},
        ],
    },
    {
        "id": "preset-pick-smiling-eye-contact",
        "name": "Mark Smiling Eye-Contact Portraits as Winners",
        "description": "Promotes sharp portraits with a smile, open eyes, and eye contact to ★ Winner + 4★.",
        "match": "all",
        "protect_edited": True,
        "protect_winners": True,
        "builtin": True,
        "conditions": [
            {"field": "any_smile", "op": "eq", "value": True},
            {"field": "any_eye_contact", "op": "eq", "value": True},
            {"field": "is_blink", "op": "eq", "value": False},
        ],
        "actions": [
            {"type": "mark_winner"},
            {"type": "set_rating", "value": 4},
        ],
    },
    {
        "id": "preset-flag-overexposed-unrated",
        "name": "Flag Overexposed Unrated Shots (Yellow)",
        "description": "Labels unrated overexposed photos Yellow with a review tag so you can inspect Blinkies without rejecting them.",
        "match": "all",
        "protect_edited": True,
        "protect_winners": True,
        "builtin": True,
        "conditions": [
            {"field": "exposure_status", "op": "eq", "value": "overexposed"},
            {"field": "xmp_rating", "op": "eq", "value": 0},
        ],
        "actions": [
            {"type": "set_label", "value": "Yellow"},
            {"type": "add_tag", "value": "GlassBox|CheckExposure"},
        ],
    },
    {
        "id": "preset-tag-missing-gps",
        "name": "Tag Photos Missing GPS Coordinates",
        "description": "Adds a GlassBox|NeedsGPS tag to photos without geotags so you can batch-assign them on the Map or via GPX.",
        "match": "all",
        "protect_edited": False,
        "protect_winners": False,
        "builtin": True,
        "conditions": [
            {"field": "has_gps", "op": "eq", "value": False},
            {"field": "media_type", "op": "eq", "value": "image"},
        ],
        "actions": [
            {"type": "add_tag", "value": "GlassBox|NeedsGPS"},
        ],
    },
    {
        "id": "preset-export-5star-winners-web",
        "name": "Auto-Export 5★ Winners (Web 2048px No-GPS)",
        "description": "Exports all 5-star ★ Winners as privacy-safe sRGB 2048px JPEGs with GPS & serial numbers stripped (originals 100% read-only).",
        "match": "all",
        "protect_edited": False,
        "protect_winners": False,
        "builtin": True,
        "conditions": [
            {"field": "xmp_rating", "op": "gte", "value": 5},
            {"field": "is_winner", "op": "eq", "value": True},
        ],
        "actions": [
            {"type": "export_preset", "value": "web_2048_no_gps"},
        ],
    },
    {
        "id": "preset-tag-ocr-documents",
        "name": "Tag Scanned Documents & Receipts (OCR)",
        "description": "Finds photos with extracted offline OCR text and tags them GlassBox|Document for quick separation from family photos.",
        "match": "all",
        "protect_edited": False,
        "protect_winners": False,
        "builtin": True,
        "conditions": [
            {"field": "has_ocr_text", "op": "eq", "value": True},
        ],
        "actions": [
            {"type": "add_tag", "value": "GlassBox|Document"},
        ],
    },
)


def validate_culling_rule(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Strictly validates and normalizes a declarative culling rule dict."""
    if not isinstance(raw, Mapping):
        raise ValueError("Culling rule must be a JSON object.")

    name = str(raw.get("name") or "").strip()
    if not name or len(name) > 120:
        raise ValueError("Rule name is required (1..120 characters).")

    raw_id = str(raw.get("id") or "").strip()
    if raw_id:
        if not _SAFE_ID_RE.match(raw_id):
            raise ValueError("Rule id must match ^[a-zA-Z0-9_-]{1,64}$.")
        rule_id = raw_id
    else:
        rule_id = f"rule-{uuid.uuid4().hex[:10]}"

    match_mode = str(raw.get("match") or "all").strip().lower()
    if match_mode not in ("all", "any"):
        raise ValueError("Rule match mode must be 'all' or 'any'.")

    raw_conds = raw.get("conditions")
    if not isinstance(raw_conds, list) or not (1 <= len(raw_conds) <= MAX_CONDITIONS_PER_RULE):
        raise ValueError(f"Rule must have between 1 and {MAX_CONDITIONS_PER_RULE} conditions.")

    norm_conds: list[dict[str, Any]] = []
    for cond in raw_conds:
        if not isinstance(cond, Mapping):
            raise ValueError("Each condition must be an object.")
        field = str(cond.get("field") or "").strip()
        op = str(cond.get("op") or "eq").strip().lower()
        val = cond.get("value")
        if field not in VALID_FIELDS:
            raise ValueError(f"Unsupported condition field: {field!r}")
        if op not in VALID_OPS:
            raise ValueError(f"Unsupported condition operator: {op!r}")

        if field in BOOL_FIELDS:
            if op not in ("eq", "neq"):
                raise ValueError(f"Boolean field '{field}' only supports 'eq' or 'neq'.")
            if isinstance(val, bool):
                norm_val: Any = val
            elif str(val).strip().lower() in ("true", "1", "yes"):
                norm_val = True
            elif str(val).strip().lower() in ("false", "0", "no"):
                norm_val = False
            else:
                raise ValueError(f"Boolean field '{field}' requires a boolean value.")
        elif field in NUMERIC_FIELDS:
            if op not in ("eq", "neq", "lt", "lte", "gt", "gte"):
                raise ValueError(f"Numeric field '{field}' does not support operator '{op}'.")
            if val is None or isinstance(val, bool):
                raise ValueError(f"Numeric field '{field}' requires a numeric value.")
            try:
                norm_val = float(val)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Numeric field '{field}' requires a numeric value.") from exc
            if not math.isfinite(norm_val):
                raise ValueError(f"Numeric field '{field}' must be a finite number.")
        else:
            if op == "in":
                if not isinstance(val, list) or not val:
                    raise ValueError(f"Operator 'in' on '{field}' requires a non-empty list.")
                norm_val = [str(x).strip() for x in val if str(x).strip()][:32]
            else:
                if op not in ("eq", "neq", "contains"):
                    raise ValueError(f"String field '{field}' only supports eq/neq/contains/in.")
                norm_val = str(val or "").strip()

        norm_conds.append({"field": field, "op": op, "value": norm_val})

    raw_actions = raw.get("actions")
    if not isinstance(raw_actions, list) or not (1 <= len(raw_actions) <= MAX_ACTIONS_PER_RULE):
        raise ValueError(f"Rule must have between 1 and {MAX_ACTIONS_PER_RULE} actions.")

    norm_actions: list[dict[str, Any]] = []
    for act in raw_actions:
        if not isinstance(act, Mapping):
            raise ValueError("Each action must be an object.")
        atype = str(act.get("type") or "").strip().lower()
        if atype not in VALID_ACTION_TYPES:
            raise ValueError(f"Unsupported action type: {atype!r}")
        if atype == "set_rating":
            try:
                r_int = int(act.get("value"))  # type: ignore[arg-type]
            except (TypeError, ValueError) as exc:
                raise ValueError("set_rating requires an integer between -1 and 5.") from exc
            if r_int < -1 or r_int > 5:
                raise ValueError("set_rating value must be between -1 and 5.")
            norm_actions.append({"type": atype, "value": r_int})
        elif atype == "set_label":
            raw_lbl = str(act.get("value") or "").strip().lower()
            if raw_lbl not in _LABEL_CANON:
                raise ValueError(f"Unsupported color label: {act.get('value')!r}")
            norm_actions.append({"type": atype, "value": _LABEL_CANON[raw_lbl]})
        elif atype == "add_tag":
            tag_val = str(act.get("value") or "").strip()
            if not tag_val or len(tag_val) > 80:
                raise ValueError("add_tag requires a non-empty tag (<= 80 chars).")
            norm_actions.append({"type": atype, "value": tag_val})
        elif atype == "export_preset":
            preset_val = str(act.get("value") or "web_2048_no_gps").strip().lower()
            if preset_val not in VALID_EXPORT_PRESETS:
                raise ValueError(f"Unsupported export_preset: {preset_val!r}")
            norm_actions.append({"type": atype, "value": preset_val})
        else:
            norm_actions.append({"type": atype})

    return {
        "id": rule_id,
        "name": name,
        "description": str(raw.get("description") or "").strip()[:300],
        "match": match_mode,
        "protect_edited": bool(raw.get("protect_edited", True)),
        "protect_winners": bool(raw.get("protect_winners", True)),
        "conditions": norm_conds,
        "actions": norm_actions,
    }


def _extract_field_value(item: Mapping[str, Any], field: str) -> Any:
    if field == "has_gps":
        lat = item.get("lat", item.get("gps_lat"))
        lon = item.get("lon", item.get("gps_lon"))
        return (lat is not None) and (lon is not None)
    if field == "has_develop_edits":
        return bool(item.get("has_develop_edits") or item.get("lr_edited") or item.get("xmp_edited"))
    if field == "is_blink":
        return bool(item.get("is_blink"))
    if field == "any_smile":
        return bool(item.get("any_smile") or item.get("any_smiling"))
    if field == "any_eye_contact":
        return bool(item.get("any_eye_contact"))
    if field == "is_stack_loser":
        return bool(item.get("is_stack_loser"))
    if field == "is_winner":
        return bool(item.get("is_winner")) or str(item.get("survey_status") or "").strip().lower() == "winner"
    if field == "has_ocr_text":
        return bool(str(item.get("ocr_text") or "").strip())
    if field in NUMERIC_FIELDS:
        raw = item.get(field)
        if raw is None:
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None
    return str(item.get(field) or "").strip()


def _match_condition(item: Mapping[str, Any], cond: Mapping[str, Any]) -> bool:
    field = cond["field"]
    op = cond["op"]
    expected = cond["value"]
    actual = _extract_field_value(item, field)

    if field in BOOL_FIELDS:
        a_bool = bool(actual)
        e_bool = bool(expected)
        return (a_bool == e_bool) if op == "eq" else (a_bool != e_bool)

    if field in NUMERIC_FIELDS:
        if actual is None:
            return False
        if op == "eq":
            return actual == expected
        if op == "neq":
            return actual != expected
        if op == "lt":
            return actual < expected
        if op == "lte":
            return actual <= expected
        if op == "gt":
            return actual > expected
        if op == "gte":
            return actual >= expected
        return False

    a_low = str(actual or "").lower()
    if op == "in":
        return a_low in {str(x).lower() for x in expected}
    e_low = str(expected or "").lower()
    if op == "eq":
        return a_low == e_low
    if op == "neq":
        return a_low != e_low
    if op == "contains":
        return bool(e_low) and (e_low in a_low)
    return False


def _is_destructive_rule(actions: Sequence[Mapping[str, Any]]) -> bool:
    for act in actions:
        atype = act.get("type")
        if atype == "mark_reject":
            return True
        if atype == "set_rating" and int(act.get("value") or 0) < 0:
            return True
    return False


def evaluate_culling_rule(
    rule: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    *,
    max_samples: int = 24,
) -> dict[str, Any]:
    """Read-only Dry-Run evaluator returning matched paths & sample preview items."""
    valid = validate_culling_rule(rule)
    match_all = valid["match"] == "all"
    destructive = _is_destructive_rule(valid["actions"])
    protect_edited = valid["protect_edited"]
    protect_winners = valid["protect_winners"]

    matched_paths: list[str] = []
    sample_items: list[dict[str, Any]] = []
    protected_skipped = 0

    for item in items:
        path = str(item.get("path") or item.get("canonical_path") or "").strip()
        if not path:
            continue

        cond_results = (_match_condition(item, c) for c in valid["conditions"])
        is_match = all(cond_results) if match_all else any(cond_results)
        if not is_match:
            continue

        # Always skip protected reference folders
        if bool(item.get("is_protected")):
            protected_skipped += 1
            continue

        if destructive:
            if protect_edited and _extract_field_value(item, "has_develop_edits"):
                protected_skipped += 1
                continue
            if protect_winners and str(item.get("survey_mark") or "").lower() == "winner":
                protected_skipped += 1
                continue

        matched_paths.append(path)
        if len(sample_items) < max(1, int(max_samples)):
            sample_items.append(
                {
                    "path": path,
                    "filename": str(item.get("filename") or os.path.basename(path)),
                    "sharpness": item.get("sharpness"),
                    "quality_score": item.get("quality_score"),
                    "xmp_rating": item.get("xmp_rating"),
                    "xmp_label": item.get("xmp_label") or "",
                    "is_blink": bool(item.get("is_blink")),
                }
            )

    return {
        "rule_id": valid["id"],
        "rule_name": valid["name"],
        "total_evaluated": len(items),
        "matched_count": len(matched_paths),
        "protected_skipped": protected_skipped,
        "matched_paths": matched_paths,
        "sample_items": sample_items,
        "actions": valid["actions"],
    }


class CullingRuleStore:
    """Thread-safe atomic JSON store for user-defined culling rules."""

    def __init__(self, path: str = CULLING_RULES_FILE) -> None:
        self.path = os.path.normpath(os.path.abspath(path))
        self._lock = threading.RLock()

    def _load_raw(self) -> list[dict[str, Any]]:
        if not os.path.isfile(self.path):
            return []
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("rules"), list):
                return [r for r in data["rules"] if isinstance(r, dict)]
        except (OSError, json.JSONDecodeError, ValueError):
            pass
        return []

    def _save_raw(self, rules: list[dict[str, Any]]) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = f"{self.path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "rules": rules}, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def list_rules(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._load_raw()

    def get_rule(self, rule_id: str) -> Optional[dict[str, Any]]:
        rid = str(rule_id or "").strip()
        for preset in STARTER_CULLING_PRESETS:
            if preset["id"] == rid:
                return dict(preset)
        with self._lock:
            for r in self._load_raw():
                if r.get("id") == rid:
                    return dict(r)
        return None

    def upsert_rule(self, raw_rule: Mapping[str, Any]) -> dict[str, Any]:
        valid = validate_culling_rule(raw_rule)
        with self._lock:
            rules = self._load_raw()
            replaced = False
            for idx, existing in enumerate(rules):
                if existing.get("id") == valid["id"]:
                    rules[idx] = valid
                    replaced = True
                    break
            if not replaced:
                if len(rules) >= MAX_SAVED_RULES:
                    raise ValueError(f"Maximum of {MAX_SAVED_RULES} saved culling rules reached.")
                rules.append(valid)
            self._save_raw(rules)
        return valid

    def delete_rule(self, rule_id: str) -> bool:
        rid = str(rule_id or "").strip()
        with self._lock:
            rules = self._load_raw()
            kept = [r for r in rules if r.get("id") != rid]
            if len(kept) == len(rules):
                return False
            self._save_raw(kept)
            return True
