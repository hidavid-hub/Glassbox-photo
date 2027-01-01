"""Tests for v9.30.1 & v9.30.2 — Local Hooks Security, /api/v1 Contract & Travel Story Preview."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.local_hooks import HOOK_EVENTS, LocalHookManager, validate_hook_spec
from config import APP_VERSION
from web_api.server import create_app


def test_hook_security_blocks_remote_ssrf_and_shell_injection(tmp_path: Path) -> None:
    # Block remote webhook SSRF
    with pytest.raises(ValueError, match="localhost"):
        validate_hook_spec(
            event="library.sync.completed",
            kind="webhook_loopback",
            target="https://evil.example.com/exfil",
        )
    with pytest.raises(ValueError, match="localhost"):
        validate_hook_spec(
            event="library.sync.completed",
            kind="webhook_loopback",
            target="http://192.168.1.50:8080/hook",
        )
    # Block shell metacharacters
    with pytest.raises(ValueError, match="invalid characters"):
        validate_hook_spec(
            event="export.completed",
            kind="script",
            target=str(tmp_path / "run.py; echo pwned"),
        )
    # Block unknown events
    with pytest.raises(ValueError, match="Unsupported hook event"):
        validate_hook_spec(
            event="system.exec",
            kind="webhook_loopback",
            target="http://127.0.0.1:9999/hook",
        )
    # Block credentials in loopback URL and non-finite timeout
    with pytest.raises(ValueError, match="credentials"):
        validate_hook_spec(
            event="export.completed",
            kind="webhook_loopback",
            target="http://user:pass@127.0.0.1:8080/hook",
        )
    with pytest.raises(ValueError, match="finite"):
        validate_hook_spec(
            event="export.completed",
            kind="webhook_loopback",
            target="http://127.0.0.1:8080/hook",
            timeout_sec=float("nan"),
        )


def test_local_hook_script_execution_and_persistence(tmp_path: Path) -> None:
    marker = tmp_path / "hook_received.json"
    script = tmp_path / "on_export.py"
    script.write_text(
        "import sys, pathlib\n"
        f"pathlib.Path(r'{marker}').write_text(sys.stdin.read(), encoding='utf-8')\n",
        encoding="utf-8",
    )
    cfg = tmp_path / "hooks.json"
    mgr = LocalHookManager(config_path=cfg)
    created = mgr.register_hook(
        event="export.completed",
        kind="script",
        target=str(script),
        label="Export Logger",
    )
    assert created["event"] == "export.completed"
    assert cfg.is_file()

    # Reload from disk and dispatch synchronously
    mgr2 = LocalHookManager(config_path=cfg)
    assert len(mgr2.list_hooks()) == 1
    results = mgr2.dispatch_sync("export.completed", {"exported_count": 3})
    assert len(results) == 1
    assert results[0]["status"] == "ok"
    assert marker.is_file()
    received = json.loads(marker.read_text(encoding="utf-8"))
    assert received["event"] == "export.completed"
    assert received["payload"]["exported_count"] == 3

    assert mgr2.remove_hook(created["id"]) is True
    assert mgr2.list_hooks() == []


def test_api_v1_schema_meta_and_hooks_endpoints() -> None:
    app = create_app()
    client = TestClient(app)

    res = client.get("/api/v1/schema/meta")
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["api_version"] == "1.0"
    assert data["app_version"] == APP_VERSION
    assert set(HOOK_EVENTS).issubset(set(data["hook_events"]))
    assert "POST /api/library/trips/preview-story" in data["frozen_contracts"]

    # Reject remote webhook via API with 400
    bad = client.post(
        "/api/v1/hooks",
        json={
            "event": "export.completed",
            "kind": "webhook_loopback",
            "target": "https://example.org/hook",
        },
    )
    assert bad.status_code == 400

    # List hooks
    lst = client.get("/api/v1/hooks")
    assert lst.status_code == 200
    assert lst.json()["ok"] is True
