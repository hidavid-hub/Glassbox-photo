"""Tests for v9.23.2 — Culling Rules Starter Presets, Security & Fuzz Audit."""

from __future__ import annotations

import math
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.culling_rules import (
    CullingRuleStore,
    MAX_ACTIONS_PER_RULE,
    MAX_CONDITIONS_PER_RULE,
    STARTER_CULLING_PRESETS,
    evaluate_culling_rule,
    validate_culling_rule,
)
from backend.library_store import LibraryStore
from web_api import server as srv


def test_all_starter_presets_validate_and_evaluate_cleanly() -> None:
    assert len(STARTER_CULLING_PRESETS) >= 5
    sample_items = [
        {
            "path": "C:/Shoot/a.jpg",
            "media_type": "image",
            "is_blink": True,
            "sharpness": 18.0,
            "exposure_status": "overexposed",
            "xmp_rating": 0,
            "lat": None,
            "lon": None,
        },
        {
            "path": "C:/Shoot/b.jpg",
            "media_type": "image",
            "is_blink": False,
            "any_smile": True,
            "any_eye_contact": True,
            "sharpness": 90.0,
            "xmp_rating": 5,
            "xmp_label": "Green",
            "survey_mark": "winner",
            "is_winner": True,
            "ocr_text": "Invoice Total CHF 42.00",
            "lat": 47.37,
            "lon": 8.54,
        },
    ]
    for preset in STARTER_CULLING_PRESETS:
        valid = validate_culling_rule(preset)
        assert valid["id"] == preset["id"]
        res = evaluate_culling_rule(valid, sample_items)
        assert res["total_evaluated"] == 2
        assert res["matched_count"] >= 1


@pytest.mark.parametrize(
    "bad_rule",
    [
        # Path traversal in rule id
        {
            "id": "../../etc/passwd",
            "name": "Traversal",
            "conditions": [{"field": "is_blink", "op": "eq", "value": True}],
            "actions": [{"type": "mark_reject"}],
        },
        # NaN / Inf numeric values
        {
            "name": "NaN Sharpness",
            "conditions": [{"field": "sharpness", "op": "lt", "value": float("nan")}],
            "actions": [{"type": "mark_reject"}],
        },
        {
            "name": "Inf Sharpness",
            "conditions": [{"field": "sharpness", "op": "lt", "value": math.inf}],
            "actions": [{"type": "mark_reject"}],
        },
        # Boolean passed for numeric field
        {
            "name": "Bool as Float",
            "conditions": [{"field": "sharpness", "op": "lt", "value": True}],
            "actions": [{"type": "mark_reject"}],
        },
        # Exceeds MAX_CONDITIONS_PER_RULE
        {
            "name": "Too Many Conditions",
            "conditions": [
                {"field": "is_blink", "op": "eq", "value": True}
                for _ in range(MAX_CONDITIONS_PER_RULE + 1)
            ],
            "actions": [{"type": "mark_reject"}],
        },
        # Exceeds MAX_ACTIONS_PER_RULE
        {
            "name": "Too Many Actions",
            "conditions": [{"field": "is_blink", "op": "eq", "value": True}],
            "actions": [{"type": "mark_reject"} for _ in range(MAX_ACTIONS_PER_RULE + 1)],
        },
        # Invalid operator for boolean field
        {
            "name": "Bad Bool Op",
            "conditions": [{"field": "is_blink", "op": "gt", "value": True}],
            "actions": [{"type": "mark_reject"}],
        },
        # Invalid label
        {
            "name": "Bad Label",
            "conditions": [{"field": "is_blink", "op": "eq", "value": True}],
            "actions": [{"type": "set_label", "value": "<script>alert(1)</script>"}],
        },
    ],
)
def test_culling_rule_fuzz_rejects_malformed_inputs(bad_rule: dict) -> None:
    with pytest.raises(ValueError):
        validate_culling_rule(bad_rule)


def test_apply_never_modifies_protected_reference_folder(tmp_path: Path) -> None:
    ref_dir = tmp_path / "ProtectedMasters"
    ref_dir.mkdir()
    master = ref_dir / "master.jpg"
    master.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)

    app = srv.create_app()
    lib = LibraryStore(str(tmp_path / "lib.db"))
    root = lib.add_root(str(ref_dir))
    with lib._connect() as conn:
        conn.execute(
            """
            INSERT INTO media_items (
                root_id, canonical_path, filename, media_type, size, mtime,
                is_blink, sharpness, is_offline
            ) VALUES (?, ?, 'master.jpg', 'image', 500000, 1750000000.0, 1, 5.0, 0)
            """,
            (int(root["id"]), str(master)),
        )
        conn.commit()

    app.state.ctx._library_store = lib
    app.state.ctx._culling_rule_store = CullingRuleStore(str(tmp_path / "rules.json"))
    app.state.ctx.folders = [str(ref_dir)]
    app.state.ctx.protected_folders = [str(ref_dir)]
    app.state.ctx.invalidate_allowed_roots_cache()

    client = TestClient(app)
    # Even with protect_edited=False and protect_winners=False, protected folder is NEVER touched
    resp = client.post(
        "/api/library/culling-rules/apply",
        json={
            "rule": {
                "name": "Aggressive Reject",
                "match": "any",
                "protect_edited": False,
                "protect_winners": False,
                "conditions": [{"field": "is_blink", "op": "eq", "value": True}],
                "actions": [{"type": "mark_reject"}],
            },
            "root_id": int(root["id"]),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["matched_count"] == 0
    assert body["protected_skipped"] == 1
    assert body["xmp_written"] == 0
    assert not (ref_dir / "master.jpg.xmp").exists()
    app.state.ctx.shutdown()
