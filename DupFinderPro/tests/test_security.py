import os
import time
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image

import backend.catalog_bridge as catalog_mod
import backend.commands as commands_mod
import backend.lightroom_bridge as lr_mod
import config as config_mod
import web_api.server as server_mod
from web_api.server import create_app


def _wait_scan(client: TestClient, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get("/api/scan/status").json()
        if not data["scanning"]:
            return data
        time.sleep(0.05)
    raise AssertionError("Scan timed out")


@pytest.fixture
def security_client(tmp_path, monkeypatch):
    vault_dir = tmp_path / "vault"
    vault_meta = vault_dir / "metadata.json"
    profiles_dir = tmp_path / "profiles"
    exports_dir = tmp_path / "exports"
    sessions_dir = tmp_path / "sessions"
    last_session_file = sessions_dir / "last_session.json"
    settings_file = tmp_path / "settings.json"
    instance_lock_file = tmp_path / "instance.json"
    log_file = tmp_path / "app.log"
    lightroom_rejects_file = tmp_path / "lightroom_rejects.json"
    darktable_rejects_file = tmp_path / "darktable_rejects.json"
    catalog_actions_file = tmp_path / "catalog_actions.json"

    monkeypatch.setattr(server_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(server_mod, "VAULT_METADATA", str(vault_meta))
    monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))
    monkeypatch.setattr(server_mod, "PROFILES_DIR", str(profiles_dir))
    monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))
    monkeypatch.setattr(server_mod, "SESSIONS_DIR", str(sessions_dir))
    monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(last_session_file))
    monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_file))
    monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(settings_file))
    monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(instance_lock_file))
    monkeypatch.setattr(server_mod, "LOG_FILE", str(log_file))
    monkeypatch.setattr(config_mod, "LOG_FILE", str(log_file))
    monkeypatch.setattr(server_mod, "LIGHTROOM_REJECTS_FILE", str(lightroom_rejects_file))
    monkeypatch.setattr(config_mod, "LIGHTROOM_REJECTS_FILE", str(lightroom_rejects_file))
    monkeypatch.setattr(lr_mod, "LIGHTROOM_REJECTS_FILE", str(lightroom_rejects_file))
    monkeypatch.setattr(catalog_mod, "LIGHTROOM_REJECTS_FILE", str(lightroom_rejects_file))
    monkeypatch.setattr(server_mod, "DARKTABLE_REJECTS_FILE", str(darktable_rejects_file))
    monkeypatch.setattr(config_mod, "DARKTABLE_REJECTS_FILE", str(darktable_rejects_file))
    monkeypatch.setattr(catalog_mod, "DARKTABLE_REJECTS_FILE", str(darktable_rejects_file))
    monkeypatch.setattr(server_mod, "CATALOG_ACTIONS_FILE", str(catalog_actions_file))
    monkeypatch.setattr(config_mod, "CATALOG_ACTIONS_FILE", str(catalog_actions_file))
    monkeypatch.setattr(catalog_mod, "CATALOG_ACTIONS_FILE", str(catalog_actions_file))

    app = create_app()
    with TestClient(app) as client:
        yield client, tmp_path


class TestSecurityPathScoping:
    def test_path_traversal_and_out_of_scope_blocked_with_403(self, security_client):
        client, tmp_path = security_client
        allowed_dir = tmp_path / "allowed_scan"
        outside_dir = tmp_path / "outside_secret"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        allowed_img = allowed_dir / "in_scope.jpg"
        allowed_copy = allowed_dir / "in_scope_copy.jpg"
        outside_img = outside_dir / "secret.jpg"
        outside_empty = outside_dir / "empty_out"
        outside_empty.mkdir()

        Image.new("RGB", (64, 64), (10, 120, 200)).save(allowed_img, format="JPEG")
        allowed_copy.write_bytes(allowed_img.read_bytes())
        Image.new("RGB", (64, 64), (200, 10, 10)).save(outside_img, format="JPEG")

        # Establish allowed scope via real scan
        assert client.post("/api/scan/start", json={"folders": [str(allowed_dir)], "mode": "exact"}).status_code == 200
        _wait_scan(client)

        traversal_path = os.path.join(str(allowed_dir), "..", "outside_secret", "secret.jpg")
        win_ini = r"C:\Windows\win.ini"
        forbidden_paths = [traversal_path, str(outside_img), win_ini]

        for bad_path in forbidden_paths:
            assert client.get("/api/thumbnail", params={"path": bad_path, "size": 64}).status_code == 403
            assert client.get("/api/image", params={"path": bad_path, "max_dim": 200}).status_code == 403
            assert client.get("/api/exif", params={"path": bad_path}).status_code == 403
            assert client.post("/api/actions/open", json={"path": bad_path, "target": "file"}).status_code == 403
            assert client.post(
                "/api/actions/process",
                json={"paths": [bad_path], "mode": "trash"},
            ).status_code == 403
            assert client.post(
                "/api/actions/hardlink",
                json={"paths": [bad_path]},
            ).status_code == 403

        assert client.post(
            "/api/actions/delete_empty",
            json={"paths": [str(outside_empty)]},
        ).status_code == 403
        assert outside_empty.exists()

        # In-scope paths MUST succeed
        assert client.get("/api/thumbnail", params={"path": str(allowed_img), "size": 64}).status_code == 200
        assert client.get("/api/image", params={"path": str(allowed_img), "max_dim": 200}).status_code == 200
        assert client.get("/api/exif", params={"path": str(allowed_img)}).status_code == 200
        with patch("web_api.server.subprocess.Popen") as mock_popen:
            r_open = client.post("/api/actions/open", json={"path": str(allowed_img), "target": "file"})
            assert r_open.status_code == 200
            assert mock_popen.called

    def test_protected_folder_blocks_delete_and_hardlink_with_403(self, security_client):
        client, tmp_path = security_client
        archive_dir = tmp_path / "protected_archive"
        incoming_dir = tmp_path / "incoming"
        protected_empty = archive_dir / "empty_sub"
        archive_dir.mkdir()
        incoming_dir.mkdir()
        protected_empty.mkdir()

        payload = b"protected security test bytes " * 80
        f_arch = archive_dir / "master.bin"
        f_inc = incoming_dir / "dup.bin"
        f_arch.write_bytes(payload)
        f_inc.write_bytes(payload)

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(archive_dir), str(incoming_dir)],
                "protected_folders": [str(archive_dir)],
                "mode": "exact",
            },
        )
        assert r_start.status_code == 200
        _wait_scan(client)

        # Direct delete/move/hardlink attempts on protected folder must return 403
        assert client.post(
            "/api/actions/process",
            json={"paths": [str(f_arch)], "mode": "trash"},
        ).status_code == 403
        assert client.post(
            "/api/actions/process",
            json={"paths": [str(f_arch)], "mode": "vault"},
        ).status_code == 403
        assert client.post(
            "/api/actions/hardlink",
            json={"paths": [str(f_arch)]},
        ).status_code == 403
        assert client.post(
            "/api/actions/delete_empty",
            json={"paths": [str(protected_empty)]},
        ).status_code == 403
        assert f_arch.exists()
        assert protected_empty.exists()

    def test_media_and_ignore_set_security_guards(self, security_client):
        client, tmp_path = security_client
        allowed_dir = tmp_path / "media_allowed"
        outside_dir = tmp_path / "media_outside"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        allowed_txt = allowed_dir / "notes.txt"
        allowed_txt.write_text("not media", encoding="utf-8")
        outside_wav = outside_dir / "secret.wav"
        outside_wav.write_bytes(b"RIFF0000WAVEfmt ")

        client.app.state.ctx.folders = [str(allowed_dir)]

        # GET /api/media outside allowed scope -> 403
        assert client.get("/api/media", params={"path": str(outside_wav)}).status_code == 403
        # GET /api/media with non-media extension inside allowed scope -> 400
        assert client.get("/api/media", params={"path": str(allowed_txt)}).status_code == 400
        # POST /api/sets/ignore with path outside allowed scope -> 403
        assert client.post(
            "/api/sets/ignore",
            json={"paths": [str(outside_wav)]},
        ).status_code == 403

    def test_rename_out_of_scope_protected_and_traversal_guards(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "rename_protected"
        allowed_dir = tmp_path / "rename_allowed"
        outside_dir = tmp_path / "rename_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        payload = b"rename security guard bytes " * 50
        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "dup.jpg"
        f_out = outside_dir / "secret.jpg"
        f_prot.write_bytes(payload)
        f_allow.write_bytes(payload)
        f_out.write_bytes(payload)

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # Out-of-scope file -> 403
        r_out = client.post(
            "/api/actions/rename",
            json={"path": str(f_out), "new_name": "renamed.jpg"},
        )
        assert r_out.status_code == 403
        assert f_out.is_file()

        # File in protected_folders -> 403
        r_prot = client.post(
            "/api/actions/rename",
            json={"path": str(f_prot), "new_name": "renamed_master.jpg"},
        )
        assert r_prot.status_code == 403
        assert f_prot.is_file()

        # Path traversal in new_name -> 400
        for bad_new_name in ("../escape.jpg", "..\\escape.jpg", "sub/escape.jpg"):
            r_trav = client.post(
                "/api/actions/rename",
                json={"path": str(f_allow), "new_name": bad_new_name},
            )
            assert r_trav.status_code == 400
        assert f_allow.is_file()

    def test_reverse_query_image_hard_write_protection_403(self, security_client):
        client, tmp_path = security_client
        ref_dir = tmp_path / "rev_ref"
        target_dir = tmp_path / "rev_target"
        quarantine_dir = tmp_path / "rev_quarantine"
        ref_dir.mkdir()
        target_dir.mkdir()

        ref_img = ref_dir / "reference.png"
        target_copy = target_dir / "copy.png"
        Image.new("RGB", (64, 64), (25, 130, 210)).save(ref_img, format="PNG")
        target_copy.write_bytes(ref_img.read_bytes())

        # Validate reference image and run reverse scan (reference outside target folder)
        r_val = client.post("/api/images/validate", json={"path": str(ref_img)})
        assert r_val.status_code == 200
        assert r_val.json()["valid"] is True

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "similar_algo": "dHash",
                "threshold": 8,
                "query_image_path": str(ref_img),
            },
        )
        assert r_start.status_code == 200
        _wait_scan(client)

        # All destructive/modifying actions on the reference image MUST return 403
        assert client.post(
            "/api/actions/process",
            json={"paths": [str(ref_img)], "mode": "vault"},
        ).status_code == 403
        assert client.post(
            "/api/actions/process",
            json={"paths": [str(ref_img)], "mode": "trash"},
        ).status_code == 403
        assert client.post(
            "/api/actions/process",
            json={
                "paths": [str(ref_img)],
                "mode": "quarantine",
                "quarantine_path": str(quarantine_dir),
            },
        ).status_code == 403
        assert client.post(
            "/api/actions/rename",
            json={"path": str(ref_img), "new_name": "hacked_ref.png"},
        ).status_code == 403
        assert ref_img.is_file()

        # Even when the reference image lives INSIDE the scanned target folder, it MUST stay write-protected
        r_start_inside = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "similar_algo": "dHash",
                "threshold": 8,
                "query_image_path": str(target_copy),
            },
        )
        assert r_start_inside.status_code == 200
        _wait_scan(client)

        assert client.post(
            "/api/actions/process",
            json={"paths": [str(target_copy)], "mode": "vault"},
        ).status_code == 403
        assert client.post(
            "/api/actions/process",
            json={"paths": [str(target_copy)], "mode": "trash"},
        ).status_code == 403
        assert client.post(
            "/api/actions/process",
            json={
                "paths": [str(target_copy)],
                "mode": "quarantine",
                "quarantine_path": str(quarantine_dir),
            },
        ).status_code == 403
        assert client.post(
            "/api/actions/rename",
            json={"path": str(target_copy), "new_name": "hacked_inside.png"},
        ).status_code == 403
        assert target_copy.is_file()


class TestSecurityProfilesHeadersAndOrigin:
    @pytest.mark.parametrize("bad_name", ["../evil", "..\\evil", "a/b", "bad name!", "x;rm", ""])
    def test_profile_name_traversal_rejected(self, security_client, bad_name):
        client, _ = security_client
        r_post = client.post("/api/profiles", json={"name": bad_name, "folders": [], "mode": "exact"})
        assert r_post.status_code in (400, 422)

    def test_profile_delete_traversal_rejected(self, security_client):
        client, _ = security_client
        r1 = client.delete("/api/profiles/..%2Fevil")
        r2 = client.delete("/api/profiles/bad!name")
        assert r1.status_code in (400, 404, 422)
        assert r2.status_code in (400, 404, 422)

    def test_security_headers_present(self, security_client):
        client, _ = security_client
        for route in ("/", "/api/version", "/api/dashboard", "/api/status"):
            resp = client.get(route)
            assert resp.status_code == 200
            assert resp.headers.get("x-content-type-options") == "nosniff"
            assert resp.headers.get("x-frame-options") == "DENY"
            assert resp.headers.get("referrer-policy") == "no-referrer"
            csp = resp.headers.get("content-security-policy", "")
            assert "default-src 'self'" in csp
            assert "script-src 'self'" in csp

    def test_cross_origin_guard(self, security_client):
        client, _ = security_client

        # Evil origin blocked with 403 on state-changing requests
        r_evil_cancel = client.post(
            "/api/scan/cancel",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cancel.status_code == 403

        r_evil_profile = client.post(
            "/api/profiles",
            json={"name": "test_prof", "folders": [], "mode": "exact"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_profile.status_code == 403

        r_evil_cache_clear = client.post(
            "/api/cache/clear",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cache_clear.status_code == 403

        r_evil_cache_prune = client.post(
            "/api/cache/prune",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cache_prune.status_code == 403

        r_evil_cache_compact = client.post(
            "/api/cache/compact",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cache_compact.status_code == 403

        r_evil_explorer = client.post(
            "/api/settings/explorer-menu",
            json={"enabled": True},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_explorer.status_code == 403

        r_evil_model_select = client.post(
            "/api/models/select",
            json={"model_name": "mobilenetv2-12.onnx"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_model_select.status_code == 403

        r_evil_consolidate = client.post(
            "/api/actions/consolidate",
            json={"target_dir": "C:\\tmp\\out", "action": "copy_best", "dry_run": True},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_consolidate.status_code == 403

        r_evil_ignore = client.post(
            "/api/sets/ignore",
            json={"paths": ["C:\\tmp\\a.jpg", "C:\\tmp\\b.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ignore.status_code == 403

        r_evil_ignore_del = client.delete(
            "/api/sets/ignored",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ignore_del.status_code == 403

        r_evil_device = client.post(
            "/api/models/device",
            json={"device": "cpu"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_device.status_code == 403

        r_evil_settings = client.patch(
            "/api/settings",
            json={"compute_device": "cpu"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_settings.status_code == 403

        r_evil_focus = client.post(
            "/api/instance/focus",
            json={"folders": [], "token": "any_token"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_focus.status_code == 403

        r_evil_rename = client.post(
            "/api/actions/rename",
            json={"path": "C:\\tmp\\a.jpg", "new_name": "b.jpg"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_rename.status_code == 403

        r_evil_validate = client.post(
            "/api/folders/validate",
            json={"paths": ["C:\\tmp"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_validate.status_code == 403

        r_evil_vault_empty = client.post(
            "/api/vault/empty",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_vault_empty.status_code == 403

        r_evil_img_validate = client.post(
            "/api/images/validate",
            json={"path": "C:\\tmp\\ref.jpg"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_img_validate.status_code == 403

        r_evil_img_dialog = client.post(
            "/api/dialog/image",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_img_dialog.status_code == 403

        r_evil_model_download = client.post(
            "/api/models/download",
            json={"model_id": "clip-vit-b32-text-int8"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_model_download.status_code == 403

        r_evil_model_delete = client.post(
            "/api/models/delete",
            json={"model_id": "clip-vit-b32-text-int8"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_model_delete.status_code == 403

        r_evil_lr_connect = client.post(
            "/api/lightroom/catalog",
            json={"catalog_path": r"C:\tmp\catalog.lrcat"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lr_connect.status_code == 403

        r_evil_lr_disconnect = client.delete(
            "/api/lightroom/catalog",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lr_disconnect.status_code == 403

        r_evil_lr_export = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lr_export.status_code == 403

        r_evil_lr_open = client.post(
            "/api/lightroom/open-plugin-folder",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lr_open.status_code == 403

        r_evil_lrcat_dialog = client.post(
            "/api/dialog/lrcat",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lrcat_dialog.status_code == 403

        r_evil_fix_exif = client.post(
            "/api/actions/fix-exif-date",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_fix_exif.status_code == 403

        r_evil_cat_connect = client.post(
            "/api/catalog/connect",
            json={"provider": "darktable", "catalog_path": r"C:\tmp\library.db"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_connect.status_code == 403

        r_evil_cat_disconnect = client.delete(
            "/api/catalog/connect",
            params={"provider": "darktable"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_disconnect.status_code == 403

        r_evil_cat_export = client.post(
            "/api/catalog/export-rejects",
            json={"provider": "darktable", "paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_export.status_code == 403

        r_evil_cat_actions = client.post(
            "/api/catalog/export-actions",
            json={"provider": "lightroom", "pick_paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_actions.status_code == 403

        r_evil_cat_open_plugin = client.post(
            "/api/catalog/open-plugin-folder",
            json={"provider": "darktable"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_open_plugin.status_code == 403

        r_evil_cat_dialog = client.post(
            "/api/dialog/catalog",
            json={"provider": "darktable"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_dialog.status_code == 403

        r_evil_cat_refresh = client.post(
            "/api/catalog/refresh",
            json={"provider": "lightroom"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_refresh.status_code == 403

        r_evil_cat_install_lua = client.post(
            "/api/catalog/install-lua-bridge",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_cat_install_lua.status_code == 403

        r_evil_autotag_suggest = client.post(
            "/api/autotag/suggest",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_autotag_suggest.status_code == 403

        r_evil_autotag_apply = client.post(
            "/api/autotag/apply",
            json={"items": {r"C:\tmp\a.jpg": ["dupfinder|ai|scene|mountain"]}},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_autotag_apply.status_code == 403

        r_evil_highlights_pick = client.post(
            "/api/highlights/pick",
            json={"paths": [r"C:\tmp\a.jpg"], "count": 5},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_highlights_pick.status_code == 403

        r_evil_copy_to_folder = client.post(
            "/api/actions/copy-to-folder",
            json={"paths": [r"C:\tmp\a.jpg"], "target_dir": r"C:\tmp\out"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_copy_to_folder.status_code == 403

        r_evil_people_cluster = client.post(
            "/api/people/cluster",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_cluster.status_code == 403

        r_evil_people_identify = client.post(
            "/api/people/identify-photo",
            json={"path": r"C:\tmp\a.jpg"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_identify.status_code == 403

        r_evil_people_merge = client.post(
            "/api/people/merge",
            json={"source_person_id": "p1", "target_person_id": "p2"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_merge.status_code == 403

        r_evil_people_unassign = client.post(
            "/api/people/unassign",
            json={"path": r"C:\tmp\a.jpg", "face_index": 0},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_unassign.status_code == 403

        r_evil_people_delete = client.delete(
            "/api/people",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_delete.status_code == 403

        r_evil_people_assign = client.post(
            "/api/people/assign",
            json={"path": r"C:\tmp\a.jpg", "face_index": 0, "person_id": "p1"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_people_assign.status_code == 403

        r_evil_clutter = client.post(
            "/api/culling/analyze-clutter",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_clutter.status_code == 403

        r_evil_survey_session = client.post(
            "/api/survey/session",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_survey_session.status_code == 403

        r_evil_survey_knockout = client.post(
            "/api/survey/knockout",
            json={"path": r"C:\tmp\a.jpg", "knocked_out": True},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_survey_knockout.status_code == 403

        r_evil_window_survey = client.post(
            "/api/window/survey",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_window_survey.status_code == 403

        r_evil_lib_roots = client.post(
            "/api/library/roots",
            json={"path": r"C:\tmp"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lib_roots.status_code == 403

        r_evil_lib_sync = client.post(
            "/api/library/sync",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lib_sync.status_code == 403

        r_evil_lib_sync_cancel = client.post(
            "/api/library/sync/cancel",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_lib_sync_cancel.status_code == 403

        r_evil_ocr_extract = client.post(
            "/api/ocr/extract",
            json={"path": r"C:\tmp\a.jpg"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_extract.status_code == 403

        r_evil_ocr_batch = client.post(
            "/api/ocr/scan-batch",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_batch.status_code == 403

        r_evil_ocr_cancel = client.post(
            "/api/ocr/cancel",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_cancel.status_code == 403

        r_evil_ocr_docdups = client.post(
            "/api/ocr/document-dups",
            json={"paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_docdups.status_code == 403

        r_evil_rebuild_protos = client.post(
            "/api/people/rebuild-prototypes",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_rebuild_protos.status_code == 403

        r_evil_ocr_engine = client.post(
            "/api/ocr/engine",
            json={"engine": "auto"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_engine.status_code == 403

        r_evil_ocr_install = client.post(
            "/api/ocr/install-rapidocr",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_install.status_code == 403

        r_evil_ocr_win_lang = client.post(
            "/api/ocr/open-windows-languages",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_ocr_win_lang.status_code == 403

        r_evil_vid_idx = client.post(
            "/api/video/index-scenes",
            json={},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_vid_idx.status_code == 403

        r_evil_vid_cancel = client.post(
            "/api/video/index-cancel",
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_vid_cancel.status_code == 403

        r_evil_vid_grab = client.post(
            "/api/video/grab-frame",
            json={"path": r"C:\tmp\clip.mp4", "timestamp_sec": 5.0},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_vid_grab.status_code == 403

        r_evil_map_settings = client.post(
            "/api/map/settings",
            json={"online_tiles": True, "tile_style": "dark"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_map_settings.status_code == 403

        r_evil_sem_enc = client.post(
            "/api/models/semantic-encoder",
            json={"encoder": "auto"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_sem_enc.status_code == 403

        r_evil_rev_face = client.post(
            "/api/people/reverse-search",
            json={"path": r"C:\tmp\a.jpg"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_rev_face.status_code == 403

        r_evil_rev_face_save = client.post(
            "/api/people/reverse-search/save",
            json={"name": "Evil", "paths": [r"C:\tmp\a.jpg"]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_rev_face_save.status_code == 403

        r_evil_collections = client.post(
            "/api/library/collections",
            json={"name": "Evil Album", "kind": "manual"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_collections.status_code == 403

        r_evil_xmp_meta = client.post(
            "/api/xmp/metadata",
            json={"paths": [r"C:\tmp\a.jpg"], "rating": 5},
            headers={"Origin": "https://evil.example"},
        )
        assert r_evil_xmp_meta.status_code == 403

        # Localhost origin allowed
        r_ok_cancel = client.post(
            "/api/scan/cancel",
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert r_ok_cancel.status_code == 200

        r_ok_profile = client.post(
            "/api/profiles",
            json={"name": "local_ok", "folders": [], "mode": "exact"},
            headers={"Origin": "http://127.0.0.1:8000"},
        )
        assert r_ok_profile.status_code == 200

    @pytest.mark.parametrize(
        "bad_model",
        ["../evil.onnx", "..\\evil.onnx", "sub/model.onnx", "bad.txt"],
    )
    def test_model_name_traversal_rejected_with_400(self, security_client, bad_model, tmp_path):
        client, _ = security_client
        scan_dir = tmp_path / "model_sec_scan"
        scan_dir.mkdir(exist_ok=True)

        r_select = client.post(
            "/api/models/select",
            json={"model_name": bad_model},
        )
        assert r_select.status_code == 400

        r_scan = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "similar",
                "similar_algo": "AI-Embedding",
                "ai_model": bad_model,
            },
        )
        assert r_scan.status_code == 400

    def test_model_catalog_traversal_and_url_injection_rejected_with_400(self, security_client):
        client, _ = security_client

        r_del_trav = client.post(
            "/api/models/delete",
            json={"model_id": "../../etc/passwd"},
        )
        assert r_del_trav.status_code == 400

        r_dl_url = client.post(
            "/api/models/download",
            json={"model_id": "https://evil.example/a.onnx"},
        )
        assert r_dl_url.status_code == 400

    @pytest.mark.parametrize(
        "payload",
        [
            {"target_dir": "relative/dir", "action": "copy_best", "dry_run": True},
            {"target_dir": r"C:\tmp\..\evil", "action": "copy_best", "dry_run": True},
            {"target_dir": r"C:\tmp\valid_out", "action": "invalid_action", "dry_run": True},
        ],
    )
    def test_consolidate_invalid_target_dir_and_action_rejected_with_400(
        self, security_client, payload
    ):
        client, _ = security_client
        resp = client.post("/api/actions/consolidate", json=payload)
        assert resp.status_code == 400

    @pytest.mark.parametrize("bad_device", ["cuda", "rocm", "mps", ""])
    def test_models_device_invalid_rejected_with_400(self, security_client, bad_device):
        client, _ = security_client
        resp = client.post("/api/models/device", json={"device": bad_device})
        assert resp.status_code == 400

    @pytest.mark.parametrize(
        "bad_payload",
        [
            {"quarantine_path": r"C:\tmp\..\evil"},
            {"quarantine_path": "../evil_quarantine"},
            {"active_ai_model": "../evil.onnx"},
            {"active_ai_model": r"..\evil.onnx"},
            {"active_ai_model": "sub/model.onnx"},
        ],
    )
    def test_settings_patch_traversal_rejected_with_400(self, security_client, bad_payload):
        client, _ = security_client
        resp = client.patch("/api/settings", json=bad_payload)
        assert resp.status_code == 400

    def test_special_xss_like_filenames_in_results_json(self, security_client):
        client, tmp_path = security_client
        scan_dir = tmp_path / "xss_scan"
        scan_dir.mkdir()

        # Windows-safe filename containing HTML/JS special chars (&, ', ;, (), =)
        img = Image.new("RGB", (64, 64), (50, 150, 50))
        f1 = scan_dir / "a'b&c=alert(1).jpg"
        f2 = scan_dir / "copy_a'b&c=alert(1).jpg"
        img.save(f1, format="JPEG")
        f2.write_bytes(f1.read_bytes())

        assert client.post("/api/scan/start", json={"folders": [str(scan_dir)], "mode": "exact"}).status_code == 200
        _wait_scan(client)

        resp = client.get("/api/results")
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("application/json")
        data = resp.json()
        assert data["total_sets"] == 1
        names = {m["name"] for m in data["sets"][0]["metas"]}
        assert "a'b&c=alert(1).jpg" in names
        assert "copy_a'b&c=alert(1).jpg" in names

    def test_instance_focus_invalid_token_and_cross_origin_rejected_with_403(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        folder = tmp_path / "focus_dir"
        folder.mkdir()

        # App without instance_token rejects any token with 403
        app_no_tok = create_app()
        with TestClient(app_no_tok) as client_no_tok:
            assert (
                client_no_tok.post(
                    "/api/instance/focus",
                    json={"folders": [str(folder)], "token": "anything"},
                ).status_code
                == 403
            )

        # App with configured instance_token rejects wrong/empty token and cross-origin requests
        app_tok = create_app(instance_token="sec_token_999")
        with TestClient(app_tok) as client_tok:
            assert (
                client_tok.post(
                    "/api/instance/focus",
                    json={"folders": [str(folder)], "token": ""},
                ).status_code
                == 403
            )
            assert (
                client_tok.post(
                    "/api/instance/focus",
                    json={"folders": [str(folder)], "token": "wrong_token"},
                ).status_code
                == 403
            )
            assert (
                client_tok.post(
                    "/api/instance/focus",
                    json={"folders": [str(folder)], "token": "sec_token_999"},
                    headers={"Origin": "https://evil.example"},
                ).status_code
                == 403
            )
            app_tok: Any = client_tok.app
            assert app_tok.state.ctx.initial_folders == []

    def test_diagnostics_redacts_home_path_and_sets_security_headers(self, security_client):
        client, tmp_path = security_client
        home = os.path.expanduser("~")
        home_slash = home.replace("\\", "/")
        log_file = tmp_path / "app.log"
        log_file.write_text(
            f"2026-12-01 12:00:00 INFO Scanning {home}\\Pictures\\private_shoot\\IMG_001.cr3\n"
            f"2026-12-01 12:00:01 WARNING Cache miss at {home_slash}/.DupFinderPro/cache.db\n",
            encoding="utf-8",
        )

        resp = client.get("/api/diagnostics")
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        csp = resp.headers.get("content-security-policy", "")
        assert "default-src 'self'" in csp
        assert "script-src 'self'" in csp

        data = resp.json()
        recent_logs = data["recent_logs"]
        text = data["text"]
        assert len(recent_logs) == 2

        joined_logs = "\n".join(recent_logs)
        assert "~" in joined_logs
        assert "~" in text
        for raw_home in {home, home_slash, home.replace("/", "\\")}:
            if raw_home and raw_home != "~":
                assert raw_home.lower() not in joined_logs.lower()
                assert raw_home.lower() not in text.lower()

    def test_lightroom_export_rejects_scope_and_protected_guards_403(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "lr_protected"
        allowed_dir = tmp_path / "lr_allowed"
        outside_dir = tmp_path / "lr_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        payload = b"lightroom security guard bytes " * 60
        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "dup.jpg"
        f_out = outside_dir / "secret.jpg"
        f_prot.write_bytes(payload)
        f_allow.write_bytes(payload)
        f_out.write_bytes(payload)

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # Out-of-scope path -> 403
        r_out = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [str(f_out)]},
        )
        assert r_out.status_code == 403

        # File in protected_folders -> 403
        r_prot = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [str(f_prot)]},
        )
        assert r_prot.status_code == 403

        # Allowed non-protected path succeeds
        r_ok = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [str(f_allow)]},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["exported"] == 1

    def test_lightroom_catalog_invalid_extension_or_missing_file_400(self, security_client):
        client, tmp_path = security_client
        bad_txt = tmp_path / "not_a_catalog.txt"
        bad_txt.write_text("hello", encoding="utf-8")
        missing_lrcat = tmp_path / "does_not_exist.lrcat"

        r_txt = client.post(
            "/api/lightroom/catalog",
            json={"catalog_path": str(bad_txt)},
        )
        assert r_txt.status_code == 400

        r_missing = client.post(
            "/api/lightroom/catalog",
            json={"catalog_path": str(missing_lrcat)},
        )
        assert r_missing.status_code == 400

    def test_fix_exif_date_out_of_scope_protected_and_cross_origin_403(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "exif_protected"
        allowed_dir = tmp_path / "exif_allowed"
        outside_dir = tmp_path / "exif_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "dup.jpg"
        f_out = outside_dir / "secret.jpg"
        img = Image.new("RGB", (64, 64), (80, 120, 160))
        img.save(f_prot, format="JPEG")
        f_allow.write_bytes(f_prot.read_bytes())
        f_out.write_bytes(f_prot.read_bytes())

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # Out-of-scope path -> 403
        r_out = client.post(
            "/api/actions/fix-exif-date",
            json={"paths": [str(f_out)]},
        )
        assert r_out.status_code == 403

        # File in protected_folders -> 403
        r_prot = client.post(
            "/api/actions/fix-exif-date",
            json={"paths": [str(f_prot)]},
        )
        assert r_prot.status_code == 403

        # Cross-origin request -> 403
        r_origin = client.post(
            "/api/actions/fix-exif-date",
            json={"paths": [str(f_allow)]},
            headers={"Origin": "https://evil.example"},
        )
        assert r_origin.status_code == 403

    def test_catalog_export_rejects_scope_and_protected_guards_403(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "cat_protected"
        allowed_dir = tmp_path / "cat_allowed"
        outside_dir = tmp_path / "cat_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        payload = b"catalog security guard bytes " * 60
        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "dup.jpg"
        f_out = outside_dir / "secret.jpg"
        f_prot.write_bytes(payload)
        f_allow.write_bytes(payload)
        f_out.write_bytes(payload)

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # Out-of-scope path -> 403
        r_out = client.post(
            "/api/catalog/export-rejects",
            json={"provider": "darktable", "paths": [str(f_out)]},
        )
        assert r_out.status_code == 403

        # File in protected_folders -> 403
        r_prot = client.post(
            "/api/catalog/export-rejects",
            json={"provider": "darktable", "paths": [str(f_prot)]},
        )
        assert r_prot.status_code == 403

        # Allowed non-protected path succeeds
        r_ok = client.post(
            "/api/catalog/export-rejects",
            json={"provider": "darktable", "paths": [str(f_allow)]},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["provider"] == "darktable"
        assert r_ok.json()["exported"] == 1

    def test_catalog_export_actions_scope_protected_and_cross_origin_403(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "cat_act_protected"
        allowed_dir = tmp_path / "cat_act_allowed"
        outside_dir = tmp_path / "cat_act_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        payload = b"catalog actions security guard bytes " * 60
        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "dup.jpg"
        f_out = outside_dir / "secret.jpg"
        f_prot.write_bytes(payload)
        f_allow.write_bytes(payload)
        f_out.write_bytes(payload)

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # Out-of-scope path in pick_paths -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={"provider": "lightroom", "pick_paths": [str(f_out)]},
            ).status_code
            == 403
        )

        # Out-of-scope path in reject_paths -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={"provider": "lightroom", "reject_paths": [str(f_out)]},
            ).status_code
            == 403
        )

        # Out-of-scope path in groups (backend leader/members & frontend best_path/paths) -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={
                    "provider": "darktable",
                    "groups": [{"leader": str(f_out), "members": [str(f_allow)], "label": "G1"}],
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={
                    "provider": "darktable",
                    "groups": [{"name": "G2", "best_path": str(f_allow), "paths": [str(f_out)]}],
                },
            ).status_code
            == 403
        )

        # Out-of-scope path in tags (list format & single tag/tag_paths format) -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={
                    "provider": "lightroom",
                    "tags": [{"tag": "Urlaub", "paths": [str(f_out)]}],
                },
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={
                    "provider": "lightroom",
                    "tag": "Urlaub",
                    "tag_paths": [str(f_out)],
                },
            ).status_code
            == 403
        )

        # File in protected reference folder in reject_paths -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={"provider": "lightroom", "reject_paths": [str(f_prot)]},
            ).status_code
            == 403
        )

        # Cross-origin request -> 403
        assert (
            client.post(
                "/api/catalog/export-actions",
                json={"provider": "lightroom", "pick_paths": [str(f_allow)]},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )

        # Allowed in-scope non-protected request succeeds
        r_ok = client.post(
            "/api/catalog/export-actions",
            json={
                "provider": "lightroom",
                "pick_paths": [str(f_prot)],
                "reject_paths": [str(f_allow)],
            },
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["ok"] is True
        assert r_ok.json()["picks"] == 1
        assert r_ok.json()["rejects"] == 1

    def test_autotag_suggest_and_apply_security_guards_403(self, security_client):
        client, tmp_path = security_client
        protected_dir = tmp_path / "autotag_protected"
        allowed_dir = tmp_path / "autotag_allowed"
        outside_dir = tmp_path / "autotag_outside"
        protected_dir.mkdir()
        allowed_dir.mkdir()
        outside_dir.mkdir()

        f_prot = protected_dir / "master.jpg"
        f_allow = allowed_dir / "loose.jpg"
        f_out = outside_dir / "secret.jpg"
        Image.new("RGB", (64, 64), (40, 120, 200)).save(f_prot, format="JPEG")
        f_allow.write_bytes(f_prot.read_bytes())
        f_out.write_bytes(f_prot.read_bytes())

        assert (
            client.post(
                "/api/scan/start",
                json={
                    "folders": [str(protected_dir), str(allowed_dir)],
                    "protected_folders": [str(protected_dir)],
                    "mode": "exact",
                },
            ).status_code
            == 200
        )
        _wait_scan(client)

        # POST /api/autotag/suggest: out-of-scope path -> 403
        assert (
            client.post(
                "/api/autotag/suggest",
                json={"paths": [str(f_out)]},
            ).status_code
            == 403
        )

        # POST /api/autotag/suggest: cross-origin -> 403
        assert (
            client.post(
                "/api/autotag/suggest",
                json={"paths": [str(f_allow)]},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )

        # POST /api/autotag/apply: out-of-scope path -> 403
        assert (
            client.post(
                "/api/autotag/apply",
                json={"items": {str(f_out): ["dupfinder|ai|scene|mountain"]}},
            ).status_code
            == 403
        )
        assert not (outside_dir / "secret.jpg.xmp").exists()

        # POST /api/autotag/apply: protected folder -> 403
        assert (
            client.post(
                "/api/autotag/apply",
                json={"items": {str(f_prot): ["dupfinder|ai|scene|mountain"]}},
            ).status_code
            == 403
        )
        assert not (protected_dir / "master.jpg.xmp").exists()

        # POST /api/autotag/apply: cross-origin -> 403
        assert (
            client.post(
                "/api/autotag/apply",
                json={"items": {str(f_allow): ["dupfinder|ai|scene|mountain"]}},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert not (allowed_dir / "loose.jpg.xmp").exists()

    def test_highlights_pick_scope_and_cross_origin_guards_403(self, security_client):
        client, tmp_path = security_client
        allowed_dir = tmp_path / "hl_allowed"
        outside_dir = tmp_path / "hl_outside"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        f_allow = allowed_dir / "in_scope.jpg"
        f_out = outside_dir / "secret.jpg"
        Image.new("RGB", (64, 64), (30, 140, 210)).save(f_allow, format="JPEG")
        f_out.write_bytes(f_allow.read_bytes())

        client.app.state.ctx.folders = [str(allowed_dir)]

        # Out-of-scope path -> 403
        assert (
            client.post(
                "/api/highlights/pick",
                json={"paths": [str(f_out)], "count": 5},
            ).status_code
            == 403
        )

        # Mixed in-scope + out-of-scope -> 403
        assert (
            client.post(
                "/api/highlights/pick",
                json={"paths": [str(f_allow), str(f_out)], "count": 5},
            ).status_code
            == 403
        )

        # Cross-origin request -> 403
        assert (
            client.post(
                "/api/highlights/pick",
                json={"paths": [str(f_allow)], "count": 5},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )

    def test_copy_to_folder_scope_and_cross_origin_guards_403(self, security_client):
        client, tmp_path = security_client
        allowed_dir = tmp_path / "copy_allowed"
        outside_dir = tmp_path / "copy_outside"
        target_dir = tmp_path / "copy_target"
        allowed_dir.mkdir()
        outside_dir.mkdir()

        f_allow = allowed_dir / "in_scope.jpg"
        f_out = outside_dir / "secret.jpg"
        Image.new("RGB", (64, 64), (30, 140, 210)).save(f_allow, format="JPEG")
        f_out.write_bytes(f_allow.read_bytes())

        client.app.state.ctx.folders = [str(allowed_dir)]

        # Out-of-scope path -> 403
        assert (
            client.post(
                "/api/actions/copy-to-folder",
                json={"paths": [str(f_out)], "target_dir": str(target_dir)},
            ).status_code
            == 403
        )
        assert not target_dir.exists()

        # Mixed in-scope + out-of-scope -> 403
        assert (
            client.post(
                "/api/actions/copy-to-folder",
                json={"paths": [str(f_allow), str(f_out)], "target_dir": str(target_dir)},
            ).status_code
            == 403
        )
        assert not target_dir.exists()

        # Cross-origin request -> 403
        assert (
            client.post(
                "/api/actions/copy-to-folder",
                json={"paths": [str(f_allow)], "target_dir": str(target_dir)},
                headers={"Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert not target_dir.exists()

        # Path traversal in target_dir -> 400
        assert (
            client.post(
                "/api/actions/copy-to-folder",
                json={"paths": [str(f_allow)], "target_dir": str(target_dir / ".." / "escape")},
            ).status_code
            == 400
        )

