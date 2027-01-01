"""Tests for v9.23.0 — Declarative Visual Culling Rule Engine (Zero eval)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.culling_rules import (
    CullingRuleStore,
    STARTER_CULLING_PRESETS,
    evaluate_culling_rule,
    validate_culling_rule,
)
from backend.library_store import LibraryStore
from web_api import server as srv


def test_culling_rule_validation_rejects_unsafe_fields_ops_and_actions() -> None:
    with pytest.raises(ValueError, match="Unsupported condition field"):
        validate_culling_rule(
            {
                "name": "Bad Field",
                "conditions": [{"field": "__import__('os')", "op": "eq", "value": "x"}],
                "actions": [{"type": "mark_reject"}],
            }
        )

    with pytest.raises(ValueError, match="Unsupported action type"):
        validate_culling_rule(
            {
                "name": "Bad Action",
                "conditions": [{"field": "is_blink", "op": "eq", "value": True}],
                "actions": [{"type": "delete_forever"}],
            }
        )

    with pytest.raises(ValueError, match="between -1 and 5"):
        validate_culling_rule(
            {
                "name": "Bad Rating",
                "conditions": [{"field": "sharpness", "op": "lt", "value": 20}],
                "actions": [{"type": "set_rating", "value": 99}],
            }
        )


def test_dry_run_protects_edited_winners_and_reference_folders() -> None:
    rule = STARTER_CULLING_PRESETS[0]  # Reject Closed Eyes or Very Blurry
    items = [
        {"path": "C:/Photos/blink_plain.jpg", "is_blink": True, "sharpness": 60.0},
        {"path": "C:/Photos/blurry_plain.jpg", "is_blink": False, "sharpness": 12.0},
        {"path": "C:/Photos/sharp_ok.jpg", "is_blink": False, "sharpness": 85.0},
        # Must be protected even though blurry/blink:
        {"path": "C:/Photos/edited_master.arw", "is_blink": True, "has_develop_edits": True},
        {"path": "C:/Photos/winner_shot.jpg", "sharpness": 10.0, "survey_mark": "winner"},
        {"path": "C:/Ref/protected_shot.jpg", "is_blink": True, "is_protected": True},
    ]

    res = evaluate_culling_rule(rule, items)
    assert res["total_evaluated"] == 6
    assert res["matched_count"] == 2
    assert res["protected_skipped"] == 3
    assert set(res["matched_paths"]) == {
        "C:/Photos/blink_plain.jpg",
        "C:/Photos/blurry_plain.jpg",
    }


def test_rule_store_crud_and_api_dry_run(tmp_path: Path) -> None:
    store = CullingRuleStore(str(tmp_path / "rules.json"))
    saved = store.upsert_rule(
        {
            "name": "Low Quality Shots",
            "match": "all",
            "conditions": [
                {"field": "quality_score", "op": "lt", "value": 30},
                {"field": "media_type", "op": "eq", "value": "image"},
            ],
            "actions": [{"type": "mark_reject"}],
        }
    )
    assert len(store.list_rules()) == 1
    assert store.get_rule(saved["id"]) is not None
    assert store.delete_rule(saved["id"]) is True
    assert store.list_rules() == []

    # API test with synthetic LibraryStore
    app = srv.create_app()
    lib = LibraryStore(str(tmp_path / "lib.db"))
    root = lib.add_root(str(tmp_path / "Shoot"))
    with lib._connect() as conn:
        conn.executemany(
            """
            INSERT INTO media_items (
                root_id, canonical_path, filename, media_type, size, mtime,
                is_blink, sharpness, quality_score, is_offline
            ) VALUES (?, ?, ?, 'image', 500000, 1750000000.0, ?, ?, ?, 0)
            """,
            [
                (int(root["id"]), "C:/Shoot/a.jpg", "a.jpg", 1, 50.0, 20.0),
                (int(root["id"]), "C:/Shoot/b.jpg", "b.jpg", 0, 88.0, 90.0),
            ],
        )
        conn.commit()
    app.state.ctx._library_store = lib
    app.state.ctx._culling_rule_store = CullingRuleStore(str(tmp_path / "api_rules.json"))

    client = TestClient(app)
    r_list = client.get("/api/library/culling-rules")
    assert r_list.status_code == 200
    assert len(r_list.json()["presets"]) >= 5

    r_dry = client.post(
        "/api/library/culling-rules/dry-run",
        json={"rule_id": "preset-reject-closed-eyes-blurry", "root_id": int(root["id"])},
    )
    assert r_dry.status_code == 200
    dry_data = r_dry.json()
    assert dry_data["matched_count"] == 1
    assert dry_data["matched_paths"] == ["C:/Shoot/a.jpg"]
    app.state.ctx.shutdown()
