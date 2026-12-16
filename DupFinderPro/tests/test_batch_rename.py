"""Tests for DupFinder Pro Phase 1 — Batch Rename Planner, Command & FastAPI Endpoints."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient

from backend.batch_rename import plan_batch_rename
from backend.commands import BatchRenameCommand
from web_api import server as web_server


def test_plan_batch_rename_tokens_sanitization_reserved_and_collisions(tmp_path):
    f1 = tmp_path / "DSC_0001.jpg"
    f2 = tmp_path / "DSC_0002.jpg"
    f3 = tmp_path / "IMG_raw.NEF"
    existing_blocker = tmp_path / "Dup_Test.jpg"

    for p in (f1, f2, f3, existing_blocker):
        p.write_bytes(b"sample-photo-bytes")

    ts = datetime(2025, 7, 14, 15, 30, 0).timestamp()
    meta = {
        str(f1): {"exif_ts": ts, "camera": "Nikon Z8"},
        str(f2): {"exif_ts": ts, "camera": 'Canon:R5*Mark/II?'},
        str(f3): {"year": 2024, "month": 11, "day": 5, "camera": "Sony A7IV"},
    }

    # 1. Standard template {YYYY}-{MM}-{DD}_{Camera}_{Seq:03} + Windows forbidden char sanitization
    plan1 = plan_batch_rename(
        [str(f1), str(f2), str(f3)],
        template="{YYYY}-{MM}-{DD}_{Camera}_{Seq:03}",
        start_seq=1,
        metadata_by_path=meta,
    )
    assert len(plan1) == 3
    assert plan1[0]["new_name"] == "2025-07-14_Nikon Z8_001.jpg"
    assert plan1[0]["changed"] is True
    assert plan1[0]["status"] == "ok"

    # Forbidden characters (: * / ?) in camera name are sanitized to _
    assert plan1[1]["new_name"] == "2025-07-14_Canon_R5_Mark_II__002.jpg"
    for bad_ch in '<>:"/\\|?*':
        assert bad_ch not in plan1[1]["new_name"]

    assert plan1[2]["new_name"] == "2024-11-05_Sony A7IV_003.NEF"

    # 2. {Orig} token preserves original stem & extension
    plan_orig = plan_batch_rename(
        [str(f1)],
        template="Trip_{Orig}",
        metadata_by_path=meta,
    )
    assert plan_orig[0]["new_name"] == "Trip_DSC_0001.jpg"

    # 3. Windows reserved device names (CON, NUL, COM1) are made safe
    plan_res = plan_batch_rename([str(f1)], template="CON")
    assert plan_res[0]["new_name"].upper() != "CON.JPG"
    assert plan_res[0]["new_name"] == "CON_.jpg"

    plan_res2 = plan_batch_rename([str(f1)], template="NUL.backup")
    assert plan_res2[0]["new_name"].upper() != "NUL.BACKUP.JPG"
    assert plan_res2[0]["new_name"].endswith("_.jpg")

    # 4. Collision-safe _1 / _2 deduplication (against both existing disk file and within batch)
    plan_col = plan_batch_rename(
        [str(f1), str(f2)],
        template="Dup_Test",
    )
    assert plan_col[0]["new_name"] == "Dup_Test_1.jpg"
    assert plan_col[1]["new_name"] == "Dup_Test_2.jpg"


def test_batch_rename_command_execute_sidecar_xmp_sync_and_undo(tmp_path):
    src1 = tmp_path / "IMG_1001.jpg"
    xmp1 = tmp_path / "IMG_1001.jpg.xmp"
    src2 = tmp_path / "IMG_1002.jpg"
    xmp2 = tmp_path / "IMG_1002.xmp"

    src1.write_bytes(b"jpeg-data-1")
    xmp1.write_text('<x:xmpmeta xmp:Rating="5"/>', encoding="utf-8")
    src2.write_bytes(b"jpeg-data-2")
    xmp2.write_text('<x:xmpmeta xmp:Rating="4"/>', encoding="utf-8")

    dst1 = tmp_path / "2025-07-14_Vacation_001.jpg"
    dst2 = tmp_path / "2025-07-14_Vacation_002.jpg"
    dst1_xmp = tmp_path / "2025-07-14_Vacation_001.jpg.xmp"
    dst2_xmp = tmp_path / "2025-07-14_Vacation_002.xmp"

    renamed_events: list[list[tuple[str, str]]] = []
    cmd = BatchRenameCommand(
        pairs=[(str(src1), str(dst1)), (str(src2), str(dst2))],
        sync_sidecars=True,
        on_renamed=lambda moved: renamed_events.append(list(moved)),
    )

    assert cmd.execute() is True
    assert not src1.exists() and dst1.is_file()
    assert not xmp1.exists() and dst1_xmp.is_file()
    assert not src2.exists() and dst2.is_file()
    assert not xmp2.exists() and dst2_xmp.is_file()
    assert dst1.read_bytes() == b"jpeg-data-1"
    assert 'xmp:Rating="5"' in dst1_xmp.read_text(encoding="utf-8")
    assert len(renamed_events) == 1 and len(renamed_events[0]) == 2

    # Full Undo must restore both original filenames AND .xmp sidecars
    assert cmd.undo() is True
    assert src1.is_file() and not dst1.exists()
    assert xmp1.is_file() and not dst1_xmp.exists()
    assert src2.is_file() and not dst2.exists()
    assert xmp2.is_file() and not dst2_xmp.exists()
    assert src1.read_bytes() == b"jpeg-data-1"
    assert 'xmp:Rating="5"' in xmp1.read_text(encoding="utf-8")
    assert 'xmp:Rating="4"' in xmp2.read_text(encoding="utf-8")


def test_batch_rename_api_security_protected_apply_undo_and_capabilities(tmp_path, monkeypatch):
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))

    work_dir = tmp_path / "work_photos"
    work_dir.mkdir()
    prot_dir = tmp_path / "protected_archive"
    prot_dir.mkdir()
    outside_dir = tmp_path / "outside_secret"
    outside_dir.mkdir()

    photo_ok = work_dir / "IMG_0010.jpg"
    xmp_ok = work_dir / "IMG_0010.jpg.xmp"
    photo_prot = prot_dir / "MASTER_01.jpg"
    photo_outside = outside_dir / "secret.jpg"

    photo_ok.write_bytes(b"ok-photo")
    xmp_ok.write_text('<x:xmpmeta xmp:Rating="5"/>', encoding="utf-8")
    photo_prot.write_bytes(b"protected-photo")
    photo_outside.write_bytes(b"secret-photo")

    app = web_server.create_app()
    with TestClient(app) as client:
        # 1. Capabilities check
        r_caps = client.get("/api/capabilities")
        assert r_caps.status_code == 200
        caps = r_caps.json()
        assert caps.get("batch_rename") is True
        assert caps.get("folder_watcher") is True

        # Register Library roots: one normal, one 🔒 Protected
        assert client.post("/api/library/roots", json={"path": str(work_dir), "is_protected": False}).status_code == 200
        assert client.post("/api/library/roots", json={"path": str(prot_dir), "is_protected": True}).status_code == 200
        app.state.ctx.protected_folders = [str(prot_dir)]

        # 2. Path traversal / outside allowed folder -> 403
        r_trav_prev = client.post(
            "/api/actions/batch-rename/preview",
            json={"paths": [str(photo_outside)], "template": "Hacked_{Seq:03}"},
        )
        assert r_trav_prev.status_code == 403

        r_trav_apply = client.post(
            "/api/actions/batch-rename/apply",
            json={"paths": [str(photo_outside)], "template": "Hacked_{Seq:03}"},
        )
        assert r_trav_apply.status_code == 403

        # 3. Protected folder: preview flags protected=True; apply-only -> 403
        r_prot_prev = client.post(
            "/api/actions/batch-rename/preview",
            json={"paths": [str(photo_prot)], "template": "Renamed_{Seq:03}"},
        )
        assert r_prot_prev.status_code == 200
        prev_prot_data = r_prot_prev.json()
        assert prev_prot_data["protected_count"] == 1
        assert prev_prot_data["items"][0]["protected"] is True

        r_prot_apply = client.post(
            "/api/actions/batch-rename/apply",
            json={"paths": [str(photo_prot)], "template": "Renamed_{Seq:03}"},
        )
        assert r_prot_apply.status_code == 403
        assert photo_prot.is_file()

        # 4. Mixed batch: protected file is skipped safely, unprotected file is renamed
        r_apply = client.post(
            "/api/actions/batch-rename/apply",
            json={
                "paths": [str(photo_prot), str(photo_ok)],
                "template": "Shoot_{Seq:03}",
                "start_seq": 1,
            },
        )
        assert r_apply.status_code == 200
        apply_data = r_apply.json()
        assert apply_data["ok"] is True
        assert apply_data["renamed"] == 1
        assert apply_data["skipped_protected"] == 1
        assert apply_data["can_undo"] is True

        renamed_path = work_dir / "Shoot_001.jpg"
        renamed_xmp = work_dir / "Shoot_001.jpg.xmp"
        assert photo_prot.is_file()
        assert not photo_ok.exists()
        assert renamed_path.is_file()
        assert renamed_xmp.is_file()

        # 5. POST /api/actions/undo restores original filename and sidecar!
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert photo_ok.is_file()
        assert xmp_ok.is_file()
        assert not renamed_path.exists()
        assert not renamed_xmp.exists()
