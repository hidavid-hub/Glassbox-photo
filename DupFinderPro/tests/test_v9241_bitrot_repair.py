"""Tests for v9.24.1 — Guided Bit-Rot Repair from Verified Healthy Backup."""

from __future__ import annotations

import hashlib
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.backup_auditor import (
    find_healthy_backup_for_corrupt,
    repair_bitrot_from_backup,
)
from web_api import server as srv


def test_bitrot_repair_dry_run_quarantine_and_double_verified_restore(tmp_path: Path) -> None:
    prim_dir = tmp_path / "DriveA"
    back_dir = tmp_path / "DriveB"
    quar_dir = tmp_path / "Quarantine"
    prim_dir.mkdir()
    back_dir.mkdir()

    healthy_bytes = b"RAW_HEALTHY_MASTER_PAYLOAD_" * 500
    corrupt_bytes = b"RAW_BITROT_DAMAGED_PAYLOAD_" * 500
    expected_sha = hashlib.sha256(healthy_bytes).hexdigest()

    corrupt_file = prim_dir / "IMG_0001.ARW"
    backup_file = back_dir / "IMG_0001.ARW"
    corrupt_file.write_bytes(corrupt_bytes)
    backup_file.write_bytes(healthy_bytes)

    # 1. Auto-locate healthy copy by SHA-256
    found = find_healthy_backup_for_corrupt(
        str(corrupt_file), expected_sha, [str(corrupt_file), str(backup_file)]
    )
    assert found is not None
    assert found["sha256"] == expected_sha

    # 2. Dry-run leaves everything untouched
    dry = repair_bitrot_from_backup(
        str(corrupt_file),
        str(backup_file),
        expected_sha256=expected_sha,
        quarantine_dir=str(quar_dir),
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert dry["repaired"] is False
    assert corrupt_file.read_bytes() == corrupt_bytes
    assert not quar_dir.exists()

    # 3. Wrong expected_sha256 is strictly rejected
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        repair_bitrot_from_backup(
            str(corrupt_file),
            str(backup_file),
            expected_sha256="0" * 64,
            quarantine_dir=str(quar_dir),
            dry_run=False,
        )
    assert corrupt_file.read_bytes() == corrupt_bytes

    # 4. Real repair quarantines damaged copy, restores verified bytes, keeps backup read-only
    res = repair_bitrot_from_backup(
        str(corrupt_file),
        str(backup_file),
        expected_sha256=expected_sha,
        quarantine_dir=str(quar_dir),
        dry_run=False,
    )
    assert res["ok"] is True
    assert res["repaired"] is True
    assert res["verified_sha256"] == expected_sha
    assert corrupt_file.read_bytes() == healthy_bytes
    assert backup_file.read_bytes() == healthy_bytes
    q_path = Path(res["quarantine_path"])
    assert q_path.is_file()
    assert q_path.read_bytes() == corrupt_bytes

    # 5. Re-running reports already_healthy
    again = repair_bitrot_from_backup(
        str(corrupt_file),
        str(backup_file),
        expected_sha256=expected_sha,
        quarantine_dir=str(quar_dir),
        dry_run=False,
    )
    assert again["already_healthy"] is True
    assert again["repaired"] is False


def test_api_integrity_repair_endpoint(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr("config.APP_DIR", str(tmp_path / "app_data"))
    prim = tmp_path / "A.arw"
    back = tmp_path / "B.arw"
    prim.write_bytes(b"DAMAGED_DATA")
    back.write_bytes(b"HEALTHY_DATA")
    sha = hashlib.sha256(b"HEALTHY_DATA").hexdigest()

    app = srv.create_app()
    app.state.ctx.folders = [str(tmp_path)]
    app.state.ctx.invalidate_allowed_roots_cache()
    client = TestClient(app)

    # Default dry_run=True
    r_dry = client.post(
        "/api/integrity/repair",
        json={"corrupt_path": str(prim), "healthy_backup_path": str(back), "expected_sha256": sha},
    )
    assert r_dry.status_code == 200
    assert r_dry.json()["dry_run"] is True
    assert prim.read_bytes() == b"DAMAGED_DATA"

    # Real repair
    r_fix = client.post(
        "/api/integrity/repair",
        json={
            "corrupt_path": str(prim),
            "healthy_backup_path": str(back),
            "expected_sha256": sha,
            "dry_run": False,
        },
    )
    assert r_fix.status_code == 200
    assert r_fix.json()["repaired"] is True
    assert prim.read_bytes() == b"HEALTHY_DATA"
    app.state.ctx.shutdown()
