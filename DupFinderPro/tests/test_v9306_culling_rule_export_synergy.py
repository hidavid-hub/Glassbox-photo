"""Tests for v9.30.6 — Culling Rules × Auto Privacy-Safe Export Action Synergy."""

from __future__ import annotations

import pytest

from backend.culling_rules import (
    STARTER_CULLING_PRESETS,
    VALID_ACTION_TYPES,
    evaluate_culling_rule,
    validate_culling_rule,
)


def test_culling_rule_supports_export_preset_action_and_builtin_preset() -> None:
    assert "export_preset" in VALID_ACTION_TYPES
    preset = next((p for p in STARTER_CULLING_PRESETS if p["id"] == "preset-export-5star-winners-web"), None)
    assert preset is not None

    norm = validate_culling_rule(preset)
    assert norm["actions"] == [{"type": "export_preset", "value": "web_2048_no_gps"}]

    items = [
        {"path": "C:/shoot/a.jpg", "xmp_rating": 5, "is_winner": True},
        {"path": "C:/shoot/b.jpg", "xmp_rating": 3, "is_winner": True},
        {"path": "C:/shoot/c.jpg", "xmp_rating": 5, "is_winner": False},
    ]
    res = evaluate_culling_rule(norm, items)
    assert res["matched_paths"] == ["C:/shoot/a.jpg"]


def test_culling_rule_rejects_unknown_export_preset() -> None:
    with pytest.raises(ValueError, match="Unsupported export_preset"):
        validate_culling_rule(
            {
                "name": "Bad Export Rule",
                "conditions": [{"field": "xmp_rating", "op": "gte", "value": 5}],
                "actions": [{"type": "export_preset", "value": "nonexistent_preset"}],
            }
        )
