"""Tests for v9.30.5 — Headless CLI `nightly` Pipeline & Local Hook Auto-Dispatch."""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

import glassbox_cli
from backend.local_hooks import LocalHookManager


def test_cli_nightly_pipeline_runs_sync_scrub_backup_and_fires_hooks(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "nightly.sqlite"
    photos_dir = tmp_path / "photos"
    photos_dir.mkdir()
    Image.new("RGB", (640, 480), (50, 100, 150)).save(photos_dir / "n1.jpg", format="JPEG", quality=85)
    Image.new("RGB", (640, 480), (150, 100, 50)).save(photos_dir / "n2.jpg", format="JPEG", quality=85)

    marker = tmp_path / "hook_events.jsonl"
    hook_script = tmp_path / "log_hook.py"
    hook_script.write_text(
        "import sys, pathlib\n"
        f"with open(r'{marker}', 'a', encoding='utf-8') as fh:\n"
        "    fh.write(sys.stdin.read().strip() + '\\n')\n",
        encoding="utf-8",
    )
    hooks_cfg = tmp_path / "hooks.json"
    mgr = LocalHookManager(config_path=hooks_cfg)
    mgr.register_hook(event="library.sync.completed", kind="script", target=str(hook_script))
    mgr.register_hook(event="scrub.completed", kind="script", target=str(hook_script))

    rc = glassbox_cli.main(
        [
            "--db",
            str(db_path),
            "--json",
            "nightly",
            "--root",
            str(photos_dir),
            "--hooks-config",
            str(hooks_cfg),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert rc in (0, 2)
    assert out["sync"]["added"] == 2
    assert out["hooks_dispatched"] == 2
    lines = [json.loads(ln) for ln in marker.read_text(encoding="utf-8").splitlines() if ln.strip()]
    events = {ln["event"] for ln in lines}
    assert events == {"library.sync.completed", "scrub.completed"}
