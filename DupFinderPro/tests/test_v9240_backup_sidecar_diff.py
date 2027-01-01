"""Tests for v9.24.0 — Archive Forensics 2.0: Primary vs. Backup Sidecar Diff Engine."""

from __future__ import annotations

import os
from pathlib import Path
import time

from fastapi.testclient import TestClient
import pytest

from backend.backup_auditor import audit_sidecar_drift
from web_api import server as srv


def test_audit_sidecar_drift_detects_all_states_readonly(tmp_path: Path) -> None:
    prim = tmp_path / "Primary"
    back = tmp_path / "Backup"
    (prim / "2026").mkdir(parents=True)
    (back / "2026").mkdir(parents=True)

    now = time.time()

    # 1. In-sync .xmp
    (prim / "2026" / "sync.arw.xmp").write_text("<xmp>same</xmp>", encoding="utf-8")
    (back / "2026" / "sync.arw.xmp").write_text("<xmp>same</xmp>", encoding="utf-8")

    # 2. Missing in backup (.pp3)
    (prim / "2026" / "only_prim.arw.pp3").write_text("[Exposure]\nCompensation=1.0\n", encoding="utf-8")

    # 3. Missing in primary (.arp)
    (back / "2026" / "only_back.raf.arp").write_text("[Crop]\nEnabled=true\n", encoding="utf-8")

    # 4. Primary newer (.xmp)
    p_new = prim / "2026" / "prim_newer.arw.xmp"
    b_old = back / "2026" / "prim_newer.arw.xmp"
    p_new.write_text("<xmp>rating=5</xmp>", encoding="utf-8")
    b_old.write_text("<xmp>rating=3</xmp>", encoding="utf-8")
    os.utime(b_old, (now - 100, now - 100))
    os.utime(p_new, (now, now))

    # 5. Backup newer (.xmp)
    p_old = prim / "2026" / "back_newer.arw.xmp"
    b_new = back / "2026" / "back_newer.arw.xmp"
    p_old.write_text("<xmp>old</xmp>", encoding="utf-8")
    b_new.write_text("<xmp>newer_backup</xmp>", encoding="utf-8")
    os.utime(p_old, (now - 100, now - 100))
    os.utime(b_new, (now, now))

    # 6. Content mismatch with identical mtime
    p_mm = prim / "2026" / "mismatch.arw.xmp"
    b_mm = back / "2026" / "mismatch.arw.xmp"
    p_mm.write_text("<xmp>AAA</xmp>", encoding="utf-8")
    b_mm.write_text("<xmp>BBB</xmp>", encoding="utf-8")
    os.utime(p_mm, (now, now))
    os.utime(b_mm, (now, now))

    res = audit_sidecar_drift(str(prim), str(back))
    assert res["ok"] is True
    assert res["total_sidecars_checked"] == 6
    assert res["in_sync_count"] == 1
    assert res["missing_in_backup_count"] == 1
    assert res["missing_in_primary_count"] == 1
    assert res["primary_newer_count"] == 1
    assert res["backup_newer_count"] == 1
    assert res["content_mismatch_count"] == 1
    assert res["drifted_total"] == 5

    # Reject identical dirs
    with pytest.raises(ValueError, match="different"):
        audit_sidecar_drift(str(prim), str(prim))


def test_api_backup_sidecar_diff_endpoint(tmp_path: Path) -> None:
    prim = tmp_path / "Primary"
    back = tmp_path / "Backup"
    prim.mkdir()
    back.mkdir()
    (prim / "a.arw.xmp").write_text("<xmp>v1</xmp>", encoding="utf-8")

    app = srv.create_app()
    app.state.ctx.folders = [str(prim), str(back)]
    app.state.ctx.invalidate_allowed_roots_cache()
    client = TestClient(app)

    resp = client.post(
        "/api/backup/sidecar-diff",
        json={"primary_dir": str(prim), "backup_dir": str(back)},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["missing_in_backup_count"] == 1
    assert body["drifted_total"] == 1

    bad = client.post(
        "/api/backup/sidecar-diff",
        json={"primary_dir": str(prim), "backup_dir": str(prim)},
    )
    assert bad.status_code == 400
    app.state.ctx.shutdown()
