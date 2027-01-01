import csv
import hashlib
import json
import os
import re
import sqlite3
import time
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import backend.catalog_bridge as catalog_mod
import backend.commands as commands_mod
import backend.lightroom_bridge as lr_mod
import config as config_mod
from config import APP_VERSION
import web_api.server as server_mod
from web_api.server import create_app


def _wait_for_scan_done(client: TestClient, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get("/api/scan/status")
        assert resp.status_code == 200
        data = resp.json()
        if not data["scanning"]:
            return data
        time.sleep(0.05)
    raise AssertionError("Scan did not complete within timeout")


@pytest.fixture
def isolated_api_client(tmp_path, monkeypatch):
    vault_dir = tmp_path / "vault"
    vault_meta = vault_dir / "metadata.json"
    exports_dir = tmp_path / "exports"
    profiles_dir = tmp_path / "profiles"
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
    monkeypatch.setattr(server_mod, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
    monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))
    monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))
    monkeypatch.setattr(server_mod, "PROFILES_DIR", str(profiles_dir))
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
        yield client, {
            "vault_dir": vault_dir,
            "vault_meta": vault_meta,
            "exports_dir": exports_dir,
            "profiles_dir": profiles_dir,
            "sessions_dir": sessions_dir,
            "last_session_file": last_session_file,
            "settings_file": settings_file,
            "instance_lock_file": instance_lock_file,
            "log_file": log_file,
            "lightroom_rejects_file": lightroom_rejects_file,
            "darktable_rejects_file": darktable_rejects_file,
            "catalog_actions_file": catalog_actions_file,
        }


class TestWebApiStaticAndVersion:
    def test_index_static_and_version(self, isolated_api_client):
        client, _ = isolated_api_client

        r_index = client.get("/")
        assert r_index.status_code == 200
        assert "GlassBox Photo" in r_index.text
        for ui_marker in (
            'data-compare-mode="diff"',
            "rename-modal",
            "btn-vault-empty",
            "btn-toggle-paste-folder",
            "about-modal",
            "btn-open-about",
            "btn-copy-diagnostics",
            "about-licenses-list",
            "toggle-ignore-companion-pairs",
            "toggle-sync-xmp",
            "btn-recent-folders",
            "import-check-modal",
            'data-mode="reverse"',
            "reverse-query-box",
            "btn-pick-query-image",
            "view-mode-control",
            'data-ctx="find-similar"',
            'data-mode="keywords"',
            "keyword-search-box",
            "input-keyword-query",
            "keyword-sensitivity-control",
            "btn-open-model-manager",
            "models-modal",
            "btn-toggle-histogram",
            "btn-lr-connect",
            "btn-lr-detect",
            "btn-lr-plugin-folder",
            "btn-send-lightroom",
            "btn-zoom-1to1",
            "btn-toggle-peaking",
            "keyword-quick-chips",
            'data-ctx="fix-exif-date"',
            'value="blurry"',
            "settings-tabs",
            'data-settings-tab="general"',
            'data-settings-tab="culling"',
            'data-settings-tab="catalog"',
            'data-settings-tab="ai"',
            'data-settings-tab="about"',
            'data-settings-pane="culling"',
            'data-settings-pane="catalog"',
            "btn-cache-compact",
            "input-sidecar-extensions",
            "catalog-provider-control",
            'data-catalog-provider="darktable"',
            "catalog-export-modal",
            "chk-cat-export-picks",
            "chk-cat-export-groups",
            "chk-cat-export-tags",
            "chk-face-culling-enabled",
            "input-blink-ear-threshold",
            "btn-eye-jump",
            "btn-face-overlay",
            "btn-smart-select-blinks",
            "result-filter-chips",
            "chip-filter-all",
            "chip-filter-blinks",
            "chip-filter-blurry",
            "chip-filter-catalog",
            "qf-chip-selected",
            "qf-chip-bursts",
            "btn-review-eye-jump",
            "btn-review-face-overlay",
            "toggle-protect-derivatives",
            "btn-catalog-refresh",
            "btn-install-dt-bridge",
            "btn-auto-tag",
            "autotag-modal",
            "btn-autotag-apply",
            "select-xmp-naming",
            "select-autotag-lang",
            "chk-autotag-season",
            "chk-autotag-location",
            "input-autotag-max",
            "keyword-parsed-chips",
            "mode-btn-highlights",
            "options-highlights",
            "input-highlight-count",
            "input-highlight-diversity",
            "chk-highlight-exclude-blinks",
            "chk-highlight-exclude-blurry",
            "copy_selected",
            "people-modal",
            "toggle-face-identity",
            "chk-autotag-people",
            "btn-dash-tab-gear",
            f"v{APP_VERSION}",
        ):
            assert ui_marker in r_index.text
        assert "quick-filter-bar" not in r_index.text

        r_js = client.get("/static/app.js")
        assert r_js.status_code == 200
        assert len(r_js.text) > 0

        r_autotag_js = client.get("/static/autotag.js")
        assert r_autotag_js.status_code == 200
        assert "createAutoTagController" in r_autotag_js.text

        r_dash_js = client.get("/static/dashboard.js")
        assert r_dash_js.status_code == 200
        assert "catalog-audit-card" in r_dash_js.text

        r_utils_js = client.get("/static/utils.js")
        assert r_utils_js.status_code == 200
        assert "no-cache" in r_utils_js.headers.get("cache-control", "").lower()
        assert "export async function apiFetch" in r_utils_js.text

        r_ver = client.get("/api/version")
        assert r_ver.status_code == 200
        payload = r_ver.json()
        assert payload["version"] == APP_VERSION
        assert re.fullmatch(r"\d+\.\d+\.\d+", APP_VERSION)
        assert payload["app_name"] == "GlassBox Photo"
        assert isinstance(payload["heic_supported"], bool)
        assert isinstance(payload["raw_supported"], bool)
        assert payload["video_supported"] is True
        assert payload["video_backend"] == "pyav"
        assert payload["audio_supported"] is True
        assert payload["audio_backend"] == "pyav"
        from backend.ai_embeddings import resolve_model_path
        from backend.text_search import is_text_search_ready

        has_mobilenet = bool(resolve_model_path("mobilenetv2-12.onnx"))
        assert payload["ai_backend"]["onnx_active"] is has_mobilenet
        if has_mobilenet:
            assert payload["ai_backend"]["model_file"] == "mobilenetv2-12.onnx"
        assert isinstance(payload["ai_backend"]["providers"], list)
        assert len(payload["ai_backend"]["providers"]) >= 1
        caps = payload["capabilities"]
        assert caps["schema_version"] == 2
        assert caps["v8_ready"] is True
        assert caps["v8_phase"] == 4
        assert caps["companion_pair_protection"] is True
        assert caps["derivative_pair_protection"] is True
        assert caps["xmp_sidecar_sync"] is True
        assert caps["health_check"] is True
        assert caps["reverse_image_search"] is True
        assert caps["grid_view"] is True
        assert caps["keyword_search"] is True
        assert caps["text_encoder_ready"] is is_text_search_ready()
        assert caps["multilingual_ready"] is True
        assert caps["model_manager"] is True
        assert caps["lightroom_bridge"] is True
        assert caps["blurry_detection"] is True
        assert caps["gps_map_link"] is True
        assert caps["rgb_histogram"] is True
        assert caps["clean_name_tiebreaker"] is True
        assert caps["focus_peaking"] is True
        assert caps["center_weighted_sharpness"] is True
        assert caps["fix_exif_date"] is True
        assert caps["lightroom_collections"] is True
        assert caps["reverse_image_cli"] is True
        assert caps["darktable_bridge"] is True
        assert caps["catalog_bridge"] is True
        assert caps["catalog_actions_v2"] is True
        assert caps["catalog_audit"] is True
        assert caps["lightroom_published_protection"] is True
        assert caps["catalog_stack_leaders"] is True
        assert caps["darktable_lua_installer"] is True
        assert caps["face_culling"] is True
        assert isinstance(caps["face_culling_ready"], bool)
        assert caps["auto_tagging"] is True
        assert caps["xmp_sidecar_writer"] is True
        assert caps["memory_release_hooks"] is True
        assert caps["compound_keyword_queries"] is True
        assert caps["offline_geo_tagging"] is True
        assert caps["highlight_picker"] is True
        assert caps["copy_to_folder"] is True
        assert ".cr3" in caps["raw_extensions"]
        assert ".nrw" in caps["raw_extensions"]


class TestWebApiScanAndResults:
    def test_exact_and_similar_scan_end_to_end_with_filter_sort_pagination(
        self, isolated_api_client, synthetic_images_dir
    ):
        client, _ = isolated_api_client
        root = str(synthetic_images_dir["root"])

        # 1. Exact duplicate scan
        r_start = client.post(
            "/api/scan/start",
            json={"folders": [root], "mode": "exact", "exact_algo": "xxHash"},
        )
        assert r_start.status_code == 200
        assert r_start.json()["started"] is True

        status = _wait_for_scan_done(client)
        assert status["mode"] == "exact"
        assert status["error"] is None
        assert status["total_sets"] >= 1

        r_exact = client.get("/api/results", params={"page": 1, "page_size": 10})
        assert r_exact.status_code == 200
        exact_data = r_exact.json()
        assert exact_data["mode"] == "exact"
        assert exact_data["total_sets"] == 1
        assert len(exact_data["sets"]) == 1
        first_set = exact_data["sets"][0]
        assert len(first_set["metas"]) == 2
        best_idx = first_set["best_index"]
        assert 0 <= best_idx < len(first_set["metas"])
        assert first_set["metas"][best_idx]["is_best"] is True
        assert sum(1 for m in first_set["metas"] if m.get("is_best")) == 1

        # 2. Similar image scan
        r_sim_start = client.post(
            "/api/scan/start",
            json={
                "folders": [root],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 8,
            },
        )
        assert r_sim_start.status_code == 200
        sim_status = _wait_for_scan_done(client)
        assert sim_status["mode"] == "similar"
        assert sim_status["total_sets"] >= 1

        for sort_mode in ("savings", "count", "similarity"):
            r_sorted = client.get(
                "/api/results",
                params={"sort": sort_mode, "page": 1, "page_size": 10},
            )
            assert r_sorted.status_code == 200
            data = r_sorted.json()
            assert data["total_sets"] >= 1
            s0 = data["sets"][0]
            assert 0 <= s0["best_index"] < len(s0["metas"])
            assert s0["metas"][s0["best_index"]]["is_best"] is True

        # Query filter matches and non-matches
        r_q_hit = client.get("/api/results", params={"q": "pattern_high"})
        assert r_q_hit.status_code == 200
        assert r_q_hit.json()["total_sets"] >= 1

        r_q_miss = client.get("/api/results", params={"q": "no_such_filename_xyz"})
        assert r_q_miss.status_code == 200
        assert r_q_miss.json()["total_sets"] == 0

    def test_scan_cancel_endpoint(self, isolated_api_client):
        client, _ = isolated_api_client
        r = client.post("/api/scan/cancel")
        assert r.status_code == 200
        assert r.json() == {"cancelled": True}

    def test_scan_start_with_exclude_patterns(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        scan_root = tmp_path / "exclude_scan"
        backup_dir = scan_root / "Backup_2025"
        sub_dir = scan_root / "photos"
        backup_dir.mkdir(parents=True)
        sub_dir.mkdir(parents=True)

        payload = b"same content for exclude test" * 50
        keep1 = scan_root / "keep1.txt"
        keep2 = sub_dir / "keep2.txt"
        bak1 = backup_dir / "bak1.txt"
        bak2 = backup_dir / "bak2.txt"
        thumbs1 = scan_root / "Thumbs.db"
        thumbs2 = sub_dir / "Thumbs.db"
        for f in (keep1, keep2, bak1, bak2, thumbs1, thumbs2):
            f.write_bytes(payload)

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_root)],
                "mode": "exact",
                "exclude_patterns": "Backup*, Thumbs.db",
            },
        )
        assert r_start.status_code == 200
        _wait_for_scan_done(client)

        results = client.get("/api/results").json()
        assert results["total_sets"] == 1
        found_paths = {m["path"] for m in results["sets"][0]["metas"]}
        assert found_paths == {str(keep1), str(keep2)}

    def test_persistent_session_save_restore_and_delete(self, isolated_api_client, synthetic_images_dir):
        client, _ = isolated_api_client
        root = str(synthetic_images_dir["root"])

        # Initially no saved session
        assert client.get("/api/session").json() == {"has_session": False}

        # Run scan -> persists session automatically
        assert client.post("/api/scan/start", json={"folders": [root], "mode": "exact"}).status_code == 200
        _wait_for_scan_done(client)

        s_info = client.get("/api/session").json()
        assert s_info["has_session"] is True
        assert s_info["mode"] == "exact"
        assert s_info["total_sets"] == 1

        # Fresh app instance restores persisted session
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            r_restore = fresh_client.post("/api/session/restore")
            assert r_restore.status_code == 200
            restored = r_restore.json()
            assert restored["restored"] is True
            assert restored["total_sets"] == 1

            r_res = fresh_client.get("/api/results")
            assert r_res.status_code == 200
            assert r_res.json()["total_sets"] == 1
            assert len(r_res.json()["sets"]) == 1

            r_del = fresh_client.delete("/api/session")
            assert r_del.status_code == 200
            assert r_del.json() == {"deleted": True}
            assert fresh_client.get("/api/session").json() == {"has_session": False}


class TestWebApiMediaExifAndProfiles:
    def test_thumbnail_image_and_exif_endpoints(self, isolated_api_client, synthetic_images_dir, tmp_path):
        client, _ = isolated_api_client
        valid_img = str(synthetic_images_dir["png_high"])
        corrupt_img = str(synthetic_images_dir["corrupt_jpg"])
        missing_img = str(tmp_path / "does_not_exist.jpg")
        txt_file = tmp_path / "plain.txt"
        txt_file.write_text("not an image", encoding="utf-8")

        # Register allowed folders in ctx to satisfy path-scoping
        client.app.state.ctx.folders = [str(synthetic_images_dir["root"]), str(tmp_path)]

        # Valid thumbnail
        r_thumb = client.get("/api/thumbnail", params={"path": valid_img, "size": 64})
        assert r_thumb.status_code == 200
        assert r_thumb.headers["content-type"].startswith("image/jpeg")
        assert len(r_thumb.content) > 0

        # 404 for missing, non-image, and corrupt files (within allowed scope)
        assert client.get("/api/thumbnail", params={"path": missing_img, "size": 64}).status_code == 404
        assert client.get("/api/thumbnail", params={"path": str(txt_file), "size": 64}).status_code == 404
        assert client.get("/api/thumbnail", params={"path": corrupt_img, "size": 64}).status_code == 404

        # High-res image preview
        r_img = client.get("/api/image", params={"path": valid_img, "max_dim": 400})
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/jpeg")
        assert len(r_img.content) > 0
        assert client.get("/api/image", params={"path": missing_img, "max_dim": 400}).status_code == 404

        # EXIF endpoint
        r_exif = client.get("/api/exif", params={"path": valid_img})
        assert r_exif.status_code == 200
        exif_data = r_exif.json()
        assert exif_data["path"] == valid_img
        assert exif_data["dimensions"] == [256, 256]
        assert exif_data["has_exif"] is False
        assert client.get("/api/exif", params={"path": missing_img}).status_code == 404

    def test_profiles_crud_isolated(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client

        # Initially empty
        assert client.get("/api/profiles").json() == {"profiles": []}

        # Save profile with spaces in name and exclude_patterns
        r_save = client.post(
            "/api/profiles",
            json={
                "name": "My Vacation Photos",
                "folders": [str(tmp_path)],
                "mode": "similar",
                "exact_algo": "xxHash",
                "similar_algo": "AI-Embedding",
                "threshold": 8,
                "exclude_patterns": "Backup*, Thumbs.db",
            },
        )
        assert r_save.status_code == 200
        assert r_save.json()["ok"] is True
        assert r_save.json()["profile"]["name"] == "My Vacation Photos"
        assert r_save.json()["profile"]["exclude_patterns"] == "Backup*, Thumbs.db"

        # List returns saved profile
        r_list = client.get("/api/profiles")
        assert r_list.status_code == 200
        profiles = r_list.json()["profiles"]
        assert len(profiles) == 1
        assert profiles[0]["name"] == "My Vacation Photos"
        assert profiles[0]["similar_algo"] == "AI-Embedding"
        assert profiles[0]["threshold"] == 8
        assert profiles[0]["exclude_patterns"] == "Backup*, Thumbs.db"

        # Delete profile (URL-encoded space)
        r_del = client.delete("/api/profiles/My%20Vacation%20Photos")
        assert r_del.status_code == 200
        assert r_del.json() == {"ok": True, "deleted": "My Vacation Photos"}
        assert client.get("/api/profiles").json() == {"profiles": []}

        # Deleting missing profile returns 404
        assert client.delete("/api/profiles/My%20Vacation%20Photos").status_code == 404


class TestWebApiActionsVaultAndExport:
    def test_process_quarantine_vault_trash_and_undo_redo(self, isolated_api_client, tmp_path):
        client, _paths = isolated_api_client
        client.app.state.ctx.folders = [str(tmp_path)]

        quarantine_dir = tmp_path / "quarantine"
        f_q = tmp_path / "q_file.txt"
        f_v = tmp_path / "v_file.txt"
        f_t = tmp_path / "t_file.txt"
        f_q.write_text("quarantine me", encoding="utf-8")
        f_v.write_text("vault me", encoding="utf-8")
        f_t.write_text("trash me", encoding="utf-8")

        # 1. Quarantine + Undo + Redo
        r_q = client.post(
            "/api/actions/process",
            json={
                "paths": [str(f_q)],
                "mode": "quarantine",
                "quarantine_path": str(quarantine_dir),
            },
        )
        assert r_q.status_code == 200
        assert r_q.json()["processed"] == 1
        assert r_q.json()["can_undo"] is True
        assert not f_q.exists()

        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert r_undo.json()["can_redo"] is True
        assert f_q.read_text(encoding="utf-8") == "quarantine me"

        r_redo = client.post("/api/actions/redo")
        assert r_redo.status_code == 200
        assert r_redo.json()["ok"] is True
        assert not f_q.exists()

        # 2. Vault move -> list -> restore -> move again -> delete
        r_v = client.post(
            "/api/actions/process",
            json={"paths": [str(f_v)], "mode": "vault"},
        )
        assert r_v.status_code == 200
        assert r_v.json()["processed"] == 1
        assert not f_v.exists()

        r_vault = client.get("/api/vault")
        assert r_vault.status_code == 200
        items = r_vault.json()["items"]
        assert len(items) == 1
        assert items[0]["original_path"] == str(f_v)
        assert items[0]["exists"] is True
        vaulted_name = items[0]["vaulted_name"]

        r_restore = client.post("/api/vault/restore", json={"vaulted_names": [vaulted_name]})
        assert r_restore.status_code == 200
        assert r_restore.json()["restored"] == 1
        assert r_restore.json()["errors"] == []
        assert f_v.read_text(encoding="utf-8") == "vault me"
        assert client.get("/api/vault").json()["items"] == []

        # Move to vault again and permanently delete from vault
        client.post("/api/actions/process", json={"paths": [str(f_v)], "mode": "vault"})
        vaulted_name_2 = client.get("/api/vault").json()["items"][0]["vaulted_name"]
        r_del = client.post("/api/vault/delete", json={"vaulted_names": [vaulted_name_2]})
        assert r_del.status_code == 200
        assert r_del.json()["deleted"] == 1
        assert r_del.json()["errors"] == []
        assert client.get("/api/vault").json()["items"] == []

        # 3. Trash mode (mocked send2trash)
        with patch("backend.commands.send2trash") as mock_trash:
            r_t = client.post(
                "/api/actions/process",
                json={"paths": [str(f_t)], "mode": "trash"},
            )
            assert r_t.status_code == 200
            assert r_t.json()["processed"] == 1
            mock_trash.assert_called_once_with(str(f_t))

    def test_delete_empty_folders_endpoint(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        client.app.state.ctx.folders = [str(tmp_path)]

        empty1 = tmp_path / "empty_one"
        empty2 = tmp_path / "empty_two"
        non_empty = tmp_path / "not_empty"
        empty1.mkdir()
        empty2.mkdir()
        non_empty.mkdir()
        (non_empty / "keep.txt").write_text("keep", encoding="utf-8")

        r = client.post(
            "/api/actions/delete_empty",
            json={"paths": [str(empty1), str(empty2), str(non_empty)]},
        )
        assert r.status_code == 200
        assert r.json()["deleted"] == 2
        assert not empty1.exists()
        assert not empty2.exists()
        assert non_empty.exists()

    def test_export_csv_json_and_html(self, isolated_api_client, synthetic_images_dir):
        client, paths = isolated_api_client
        root = str(synthetic_images_dir["root"])

        client.post("/api/scan/start", json={"folders": [root], "mode": "exact"})
        _wait_for_scan_done(client)

        # CSV export
        r_csv = client.post("/api/export", json={"format": "csv"})
        assert r_csv.status_code == 200
        csv_path = r_csv.json()["path"]
        assert os.path.isfile(csv_path)
        assert os.path.dirname(csv_path) == str(paths["exports_dir"])
        with open(csv_path, "r", encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
            assert len(rows) >= 3

        # JSON export
        r_json = client.post("/api/export", json={"format": "json"})
        assert r_json.status_code == 200
        json_path = r_json.json()["path"]
        assert os.path.isfile(json_path)
        with open(json_path, "r", encoding="utf-8") as f:
            payload = json.load(f)
            assert payload["version"] == APP_VERSION
            assert payload["total_sets"] >= 1

        # HTML export
        r_html = client.post("/api/export", json={"format": "html"})
        assert r_html.status_code == 200
        html_path = r_html.json()["path"]
        assert os.path.isfile(html_path)
        html_text = open(html_path, "r", encoding="utf-8").read()
        assert "Duplicate File Report" in html_text

    def test_video_scan_results_and_thumbnail(self, isolated_api_client, tmp_path):
        from tests.test_video_and_hardlink import _make_synthetic_video

        client, _ = isolated_api_client
        vid_dir = tmp_path / "videos"
        vid_dir.mkdir()
        v1 = _make_synthetic_video(vid_dir / "v1.mp4", variant="pattern_a", bit_rate=400_000)
        _make_synthetic_video(vid_dir / "v2.mp4", variant="pattern_a", bit_rate=220_000)
        _make_synthetic_video(vid_dir / "v3.mp4", variant="pattern_b", bit_rate=400_000)

        r_start = client.post(
            "/api/scan/start",
            json={"folders": [str(vid_dir)], "mode": "videos", "threshold": 10},
        )
        assert r_start.status_code == 200
        status = _wait_for_scan_done(client)
        assert status["mode"] == "videos"
        assert status["total_sets"] == 1

        res = client.get("/api/results").json()
        assert res["mode"] == "videos"
        assert res["total_sets"] == 1
        metas = res["sets"][0]["metas"]
        assert len(metas) == 2
        assert all(m["duration"] is not None and m["duration"] > 0.5 for m in metas)

        # Video thumbnail endpoint returns valid JPEG
        r_thumb = client.get("/api/thumbnail", params={"path": str(v1), "size": 64})
        assert r_thumb.status_code == 200
        assert r_thumb.headers["content-type"].startswith("image/jpeg")
        assert len(r_thumb.content) > 0

    def test_hardlink_action_mode_guard_all_selected_and_success(
        self, isolated_api_client, tmp_path, monkeypatch
    ):
        import shutil

        client, _ = isolated_api_client
        real_os_link = os.link

        def _safe_link(src, dst):
            try:
                real_os_link(src, dst)
            except PermissionError:
                shutil.copy2(src, dst)

        monkeypatch.setattr(os, "link", _safe_link)

        scan_dir = tmp_path / "hl_scan"
        scan_dir.mkdir()
        payload = b"hardlink duplicate bytes " * 100
        f1 = scan_dir / "orig.bin"
        f2 = scan_dir / "copy.bin"
        f1.write_bytes(payload)
        f2.write_bytes(payload)

        # Outside exact mode -> 400
        client.app.state.ctx.mode = "similar"
        client.app.state.ctx.folders = [str(scan_dir)]
        r_bad_mode = client.post("/api/actions/hardlink", json={"paths": [str(f2)]})
        assert r_bad_mode.status_code == 400

        # Exact scan
        assert client.post("/api/scan/start", json={"folders": [str(scan_dir)], "mode": "exact"}).status_code == 200
        _wait_for_scan_done(client)

        # Selecting ALL files in set -> skipped safely
        r_all = client.post("/api/actions/hardlink", json={"paths": [str(f1), str(f2)]})
        assert r_all.status_code == 200
        all_data = r_all.json()
        assert all_data["linked"] == 0
        assert all_data["skipped"] == 2
        assert len(all_data["warnings"]) >= 1

        # Selecting 1 file -> linked + undoable
        r_ok = client.post("/api/actions/hardlink", json={"paths": [str(f2)]})
        assert r_ok.status_code == 200
        ok_data = r_ok.json()
        assert ok_data["linked"] == 1
        assert ok_data["bytes_saved"] == len(payload)
        assert ok_data["can_undo"] is True

        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True


class TestWebApiV74Features:
    def test_bootstrap_initial_folders_version_and_explorer_menu(self, tmp_path, monkeypatch):
        root = str(tmp_path / "cli_folder")
        os.makedirs(root, exist_ok=True)

        monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(tmp_path / "settings.json"))
        monkeypatch.setattr(server_mod, "is_explorer_menu_supported", lambda: True)
        monkeypatch.setattr(server_mod, "is_explorer_menu_enabled", lambda: False)

        app = create_app(initial_folders=[root])
        with TestClient(app) as client:
            resp = client.get("/api/bootstrap")
            assert resp.status_code == 200
            data = resp.json()
            assert data["initial_folders"] == [os.path.normpath(root)]
            assert data["version"] == APP_VERSION
            assert data["explorer_menu"] == {"supported": True, "enabled": False}
            assert isinstance(data.get("settings"), dict)
            caps = data["capabilities"]
            assert caps["schema_version"] == 2
            assert caps["v8_ready"] is True
            assert caps["v8_phase"] == 4
            assert caps["companion_pair_protection"] is True
            assert caps["derivative_pair_protection"] is True
            assert caps["xmp_sidecar_sync"] is True
            assert caps["health_check"] is True
            assert caps["reverse_image_search"] is True
            assert caps["grid_view"] is True
            from backend.text_search import is_text_search_ready

            assert caps["keyword_search"] is True
            assert caps["text_encoder_ready"] is is_text_search_ready()
            assert caps["multilingual_ready"] is True
            assert caps["model_manager"] is True
            assert caps["lightroom_bridge"] is True
            assert caps["blurry_detection"] is True
            assert caps["gps_map_link"] is True
            assert caps["rgb_histogram"] is True
            assert caps["clean_name_tiebreaker"] is True
            assert caps["focus_peaking"] is True
            assert caps["center_weighted_sharpness"] is True
            assert caps["fix_exif_date"] is True
            assert caps["lightroom_collections"] is True
            assert caps["reverse_image_cli"] is True
            assert caps["darktable_bridge"] is True
            assert caps["catalog_bridge"] is True
            assert caps["catalog_actions_v2"] is True
            assert caps["catalog_audit"] is True
            assert caps["lightroom_published_protection"] is True
            assert caps["catalog_stack_leaders"] is True
            assert caps["darktable_lua_installer"] is True
            assert caps["face_culling"] is True
            assert isinstance(caps["face_culling_ready"], bool)
            assert caps["auto_tagging"] is True
            assert caps["xmp_sidecar_writer"] is True
            assert caps["memory_release_hooks"] is True
            assert caps["compound_keyword_queries"] is True
            assert caps["offline_geo_tagging"] is True
            assert caps["highlight_picker"] is True
            assert caps["copy_to_folder"] is True
            assert ".cr3" in caps["raw_extensions"]
            assert ".nrw" in caps["raw_extensions"]

    def test_protected_folders_results_and_action_guards(
        self, isolated_api_client, tmp_path, monkeypatch
    ):
        import shutil

        client, _ = isolated_api_client
        real_os_link = os.link

        def _safe_link(src, dst):
            try:
                real_os_link(src, dst)
            except PermissionError:
                shutil.copy2(src, dst)

        monkeypatch.setattr(os, "link", _safe_link)

        archive_dir = tmp_path / "archive"
        incoming_dir = tmp_path / "incoming"
        archive_dir.mkdir()
        incoming_dir.mkdir()

        payload = b"protected duplicate content " * 100
        f_arch = archive_dir / "photo_master.bin"
        f_inc = incoming_dir / "photo_copy.bin"
        # Make incoming older than archive to prove protected overrides mtime for is_best
        f_inc.write_bytes(payload)
        f_arch.write_bytes(payload)
        os.utime(f_inc, (1_600_000_000, 1_600_000_000))
        os.utime(f_arch, (1_700_000_000, 1_700_000_000))

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(archive_dir), str(incoming_dir)],
                "protected_folders": [str(archive_dir)],
                "mode": "exact",
            },
        )
        assert r_start.status_code == 200
        _wait_for_scan_done(client)

        r_res = client.get("/api/results", params={"all": "true"})
        assert r_res.status_code == 200
        res_data = r_res.json()
        assert res_data["total_sets"] == 1
        metas_by_path = {m["path"]: m for m in res_data["sets"][0]["metas"]}
        assert metas_by_path[str(f_arch)]["is_protected"] is True
        assert metas_by_path[str(f_arch)]["is_best"] is True
        assert metas_by_path[str(f_inc)]["is_protected"] is False
        assert metas_by_path[str(f_inc)]["is_best"] is False

        # Protected file must be rejected with 403 for process & hardlink
        r_proc_prot = client.post(
            "/api/actions/process",
            json={"paths": [str(f_arch)], "mode": "vault"},
        )
        assert r_proc_prot.status_code == 403
        r_hl_prot = client.post(
            "/api/actions/hardlink",
            json={"paths": [str(f_arch)]},
        )
        assert r_hl_prot.status_code == 403
        assert f_arch.exists()

        # Unprotected file works normally for hardlink (+ undo) and process (vault)
        r_hl_ok = client.post(
            "/api/actions/hardlink",
            json={"paths": [str(f_inc)]},
        )
        assert r_hl_ok.status_code == 200
        assert r_hl_ok.json()["linked"] == 1
        assert client.post("/api/actions/undo").status_code == 200

        r_proc_ok = client.post(
            "/api/actions/process",
            json={"paths": [str(f_inc)], "mode": "vault"},
        )
        assert r_proc_ok.status_code == 200
        assert r_proc_ok.json()["processed"] == 1
        assert not f_inc.exists()
        assert f_arch.exists()

    def test_cache_stats_prune_and_clear_endpoints(
        self, isolated_api_client, isolated_hash_cache, tmp_path
    ):
        client, _ = isolated_api_client
        f_keep = tmp_path / "cache_keep.bin"
        f_drop = tmp_path / "cache_drop.bin"
        f_keep.write_bytes(b"keep-bytes")
        f_drop.write_bytes(b"drop-bytes")

        st_keep = os.stat(f_keep)
        st_drop = os.stat(f_drop)
        isolated_hash_cache.set(str(f_keep), st_keep.st_size, st_keep.st_mtime_ns, "full:xxHash", "h1")
        isolated_hash_cache.set(str(f_drop), st_drop.st_size, st_drop.st_mtime_ns, "full:xxHash", "h2")

        r_stats = client.get("/api/cache/stats")
        assert r_stats.status_code == 200
        stats = r_stats.json()
        assert stats["enabled"] is True
        assert stats["entry_count"] == 2
        assert stats["size_bytes"] > 0

        os.remove(f_drop)
        r_prune = client.post("/api/cache/prune")
        assert r_prune.status_code == 200
        prune_data = r_prune.json()
        assert prune_data["removed"] == 1
        assert prune_data["remaining"] == 1

        r_clear = client.post("/api/cache/clear")
        assert r_clear.status_code == 200
        clear_data = r_clear.json()
        assert clear_data["removed"] == 1
        assert clear_data["remaining"] == 0

        assert client.get("/api/cache/stats").json()["entry_count"] == 0

    def test_explorer_menu_settings_endpoints(self, isolated_api_client, monkeypatch):
        client, _ = isolated_api_client
        state = {"enabled": False}

        def _fake_supported():
            return True

        def _fake_is_enabled():
            return state["enabled"]

        def _fake_set_enabled(enabled: bool):
            state["enabled"] = bool(enabled)
            return {
                "supported": True,
                "enabled": state["enabled"],
                "command": '"python.exe" "main_v7.py" --folder "%1"' if state["enabled"] else None,
            }

        monkeypatch.setattr(server_mod, "is_explorer_menu_supported", _fake_supported)
        monkeypatch.setattr(server_mod, "is_explorer_menu_enabled", _fake_is_enabled)
        monkeypatch.setattr(server_mod, "set_explorer_menu_enabled", _fake_set_enabled)

        r_get_0 = client.get("/api/settings/explorer-menu")
        assert r_get_0.status_code == 200
        assert r_get_0.json() == {"supported": True, "enabled": False}

        r_post_on = client.post("/api/settings/explorer-menu", json={"enabled": True})
        assert r_post_on.status_code == 200
        assert r_post_on.json()["enabled"] is True
        assert r_post_on.json()["supported"] is True
        assert client.get("/api/settings/explorer-menu").json() == {"supported": True, "enabled": True}

        r_post_off = client.post("/api/settings/explorer-menu", json={"enabled": False})
        assert r_post_off.status_code == 200
        assert r_post_off.json()["enabled"] is False
        assert r_post_off.json()["command"] is None
        assert client.get("/api/settings/explorer-menu").json() == {"supported": True, "enabled": False}


class TestWebApiV75Models:
    def test_models_list_and_select(self, isolated_api_client):
        from backend.ai_embeddings import resolve_model_path

        if not (
            resolve_model_path("mobilenetv2-12.onnx")
            and resolve_model_path("clip-vit-b32-vision-int8.onnx")
        ):
            pytest.skip("Vision ONNX models (MobileNetV2 / CLIP) not installed")
        client, _ = isolated_api_client

        r_list = client.get("/api/models")
        assert r_list.status_code == 200
        data = r_list.json()
        assert isinstance(data["providers"], list) and len(data["providers"]) >= 1
        by_name = {m["name"]: m for m in data["models"]}
        assert "mobilenetv2-12.onnx" in by_name
        assert "clip-vit-b32-vision-int8.onnx" in by_name

        for name, expected_preset in (
            ("mobilenetv2-12.onnx", "imagenet"),
            ("clip-vit-b32-vision-int8.onnx", "clip"),
        ):
            entry = by_name[name]
            assert entry["preset"] == expected_preset
            assert isinstance(entry["size_mb"], (int, float)) and entry["size_mb"] > 0
            assert isinstance(entry["label"], str) and len(entry["label"]) > 0

        # Switch to CLIP model
        r_clip = client.post(
            "/api/models/select",
            json={"model_name": "clip-vit-b32-vision-int8.onnx"},
        )
        assert r_clip.status_code == 200
        clip_data = r_clip.json()
        assert clip_data["ok"] is True
        assert clip_data["active_model"] == "clip-vit-b32-vision-int8.onnx"
        assert client.get("/api/models").json()["active_model"] == "clip-vit-b32-vision-int8.onnx"

        # Switch back to MobileNetV2
        r_mb = client.post(
            "/api/models/select",
            json={"model_name": "mobilenetv2-12.onnx"},
        )
        assert r_mb.status_code == 200
        assert r_mb.json()["active_model"] == "mobilenetv2-12.onnx"
        assert client.get("/api/models").json()["active_model"] == "mobilenetv2-12.onnx"

        # Non-existent model -> 404
        r_missing = client.post(
            "/api/models/select",
            json={"model_name": "nonexistent-model.onnx"},
        )
        assert r_missing.status_code == 404

    def test_scan_start_ai_embedding_with_clip_model(self, isolated_api_client, synthetic_images_dir):
        from backend.ai_embeddings import resolve_model_path

        if not resolve_model_path("clip-vit-b32-vision-int8.onnx"):
            pytest.skip("CLIP Vision ONNX model not installed")
        client, _ = isolated_api_client
        root = str(synthetic_images_dir["root"])

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [root],
                "mode": "similar",
                "similar_algo": "AI-Embedding",
                "ai_model": "clip-vit-b32-vision-int8.onnx",
                "compute_device": "cpu",
                "threshold": 10,
            },
        )
        assert r_start.status_code == 200
        assert r_start.json()["started"] is True

        status = _wait_for_scan_done(client, timeout=30.0)
        assert status["error"] is None
        assert status["mode"] == "similar"
        assert status["total_sets"] >= 1


class TestWebApiV76Features:
    def test_consolidate_dry_run_copy_best_and_undo(self, isolated_api_client, tmp_path):
        from datetime import datetime

        client, _ = isolated_api_client
        scan_dir = tmp_path / "consolidate_src"
        target_dir = tmp_path / "consolidate_out"
        scan_dir.mkdir()

        payload = b"consolidate best test bytes " * 100
        f1 = scan_dir / "best_photo.bin"
        f2 = scan_dir / "dup_photo.bin"
        f1.write_bytes(payload)
        f2.write_bytes(payload)

        fixed_ts = datetime(2025, 8, 20, 10, 0, 0).timestamp()
        os.utime(f1, (fixed_ts, fixed_ts))
        os.utime(f2, (fixed_ts + 3600, fixed_ts + 3600))

        assert client.post("/api/scan/start", json={"folders": [str(scan_dir)], "mode": "exact"}).status_code == 200
        _wait_for_scan_done(client)

        # 1. Dry run returns preview without creating target_dir or copying files
        r_dry = client.post(
            "/api/actions/consolidate",
            json={
                "target_dir": str(target_dir),
                "action": "copy_best",
                "organize_by_date": True,
                "dry_run": True,
            },
        )
        assert r_dry.status_code == 200
        dry_data = r_dry.json()
        assert dry_data["dry_run"] is True
        assert dry_data["sets_count"] == 1
        assert dry_data["best_count"] == 1
        assert len(dry_data["sample_destinations"]) == 1
        assert not target_dir.exists()

        # 2. Execute copy_best with organize_by_date=True -> YYYY/YYYY-MM/...
        r_exec = client.post(
            "/api/actions/consolidate",
            json={
                "target_dir": str(target_dir),
                "action": "copy_best",
                "organize_by_date": True,
                "dry_run": False,
            },
        )
        assert r_exec.status_code == 200
        exec_data = r_exec.json()
        assert exec_data["dry_run"] is False
        assert exec_data["consolidated"] == 1
        assert exec_data["can_undo"] is True

        expected_subdir = target_dir / "2025" / "2025-08"
        assert expected_subdir.is_dir()
        copied_files = list(expected_subdir.iterdir())
        assert len(copied_files) == 1
        assert copied_files[0].read_bytes() == payload
        assert f1.exists() and f2.exists()

        # 3. Undo deletes the created copies cleanly
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert not copied_files[0].exists()
        assert not expected_subdir.exists()

    def test_consolidate_move_best_vault_dupes_protected_and_undo(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        archive_dir = tmp_path / "archive_prot"
        incoming_dir = tmp_path / "incoming_unprot"
        target_dir = tmp_path / "consolidated_library"
        archive_dir.mkdir()
        incoming_dir.mkdir()

        payload = b"protected consolidate bytes " * 120
        f_arch = archive_dir / "master.bin"
        f_inc = incoming_dir / "copy.bin"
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
        _wait_for_scan_done(client)

        r_exec = client.post(
            "/api/actions/consolidate",
            json={
                "target_dir": str(target_dir),
                "action": "move_best_vault_dupes",
                "organize_by_date": False,
                "dry_run": False,
            },
        )
        assert r_exec.status_code == 200
        data = r_exec.json()
        assert data["consolidated"] == 1
        assert data["vaulted"] == 1
        assert data["can_undo"] is True

        # Protected BEST file must remain untouched (only copied to target_dir)
        assert f_arch.exists()
        assert f_arch.read_bytes() == payload
        copied = list(target_dir.iterdir())
        assert len(copied) == 1
        assert copied[0].read_bytes() == payload

        # Unprotected duplicate moved to Vault
        assert not f_inc.exists()
        assert len(client.get("/api/vault").json()["items"]) == 1

        # Undo restores duplicate from Vault and deletes copy in target_dir
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert f_arch.exists()
        assert f_inc.exists() and f_inc.read_bytes() == payload
        assert not copied[0].exists()
        assert client.get("/api/vault").json()["items"] == []

    def test_cloned_folders_detected_in_results(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        archive_dir = tmp_path / "archive"
        backup_copy = tmp_path / "backup_copy"
        archive_dir.mkdir()
        backup_copy.mkdir()

        p1 = b"cloned file one " * 100
        p2 = b"cloned file two " * 100
        (archive_dir / "a1.bin").write_bytes(p1)
        (archive_dir / "a2.bin").write_bytes(p2)
        b1 = backup_copy / "a1_copy.bin"
        b2 = backup_copy / "a2_copy.bin"
        b1.write_bytes(p1)
        b2.write_bytes(p2)

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(archive_dir), str(backup_copy)],
                "protected_folders": [str(archive_dir)],
                "mode": "exact",
            },
        )
        assert r_start.status_code == 200
        _wait_for_scan_done(client)

        r_res = client.get("/api/results")
        assert r_res.status_code == 200
        cloned = r_res.json()["dashboard_stats"]["cloned_folders"]
        assert len(cloned) >= 1
        match = next(c for c in cloned if c["redundant_folder"] == str(backup_copy))
        assert match["reference_folder"] == str(archive_dir)
        assert match["overlap_pct"] >= 80.0
        assert match["duplicate_count"] == 2
        assert set(match["redundant_paths"]) == {str(b1), str(b2)}
        assert all(not p.startswith(str(archive_dir)) for p in match["redundant_paths"])

    def test_burst_mode_scan_and_profile(self, isolated_api_client, tmp_path):
        from PIL import Image, ImageDraw

        client, _ = isolated_api_client

        # Save profile with burst_mode=True
        r_prof = client.post(
            "/api/profiles",
            json={
                "name": "Burst Profile",
                "folders": [str(tmp_path)],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 5,
                "burst_mode": True,
            },
        )
        assert r_prof.status_code == 200
        assert r_prof.json()["profile"]["burst_mode"] is True

        # Create 2 slightly different burst frames within <= 3s
        burst_dir = tmp_path / "api_burst"
        burst_dir.mkdir()
        for idx, shift in enumerate((0, 10)):
            img = Image.new("RGB", (256, 256), (230, 235, 240))
            draw = ImageDraw.Draw(img)
            draw.rectangle([20, 20, 120, 120], fill=(30, 70, 180))
            draw.ellipse([100 + shift, 80, 210 + shift, 190], fill=(200, 50, 40))
            draw.line([0, 240, 255, 20], fill=(20, 20, 20), width=6)
            p = burst_dir / f"burst_{idx}.jpg"
            img.save(p, format="JPEG", quality=92)
            os.utime(p, (1_750_000_000.0 + idx, 1_750_000_000.0 + idx))

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(burst_dir)],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 0,
                "burst_mode": True,
            },
        )
        assert r_start.status_code == 200
        status = _wait_for_scan_done(client)
        assert status["error"] is None
        assert status["total_sets"] == 1

        res = client.get("/api/results").json()
        assert res["total_sets"] == 1
        assert "is_burst" in res["sets"][0]
        assert res["sets"][0]["is_burst"] is True


class TestWebApiV77Features:
    def test_audio_scan_results_ranking_media_and_elapsed_sec(self, isolated_api_client, tmp_path):
        from tests.test_audio_and_v77 import (
            _synthesize_melody_pcm,
            _write_encoded_audio,
            _write_wav,
        )

        client, _ = isolated_api_client
        audio_dir = tmp_path / "audio_api"
        audio_dir.mkdir()

        pcm_a = _synthesize_melody_pcm("melody_a")
        pcm_b = _synthesize_melody_pcm("melody_b")

        f_flac = _write_encoded_audio(audio_dir / "song_lossless.flac", pcm_a, codec="flac", sample_rate=44100)
        f_m4a = _write_encoded_audio(
            audio_dir / "song_lossy.m4a", pcm_a, codec="aac", sample_rate=44100, bit_rate=128_000
        )
        _write_wav(audio_dir / "different.wav", pcm_b, sample_rate=44100)

        r_start = client.post(
            "/api/scan/start",
            json={"folders": [str(audio_dir)], "mode": "audio", "threshold": 8},
        )
        assert r_start.status_code == 200
        status = _wait_for_scan_done(client)
        assert status["mode"] == "audio"
        assert status["error"] is None
        assert status["total_sets"] == 1
        assert "elapsed_sec" in status
        assert isinstance(status["elapsed_sec"], (int, float)) and status["elapsed_sec"] >= 0.0

        res = client.get("/api/results").json()
        assert res["mode"] == "audio"
        assert res["total_sets"] == 1
        metas_by_path = {m["path"]: m for m in res["sets"][0]["metas"]}
        assert set(metas_by_path.keys()) == {str(f_flac), str(f_m4a)}

        # Lossless FLAC must rank as BEST over lossy AAC
        assert metas_by_path[str(f_flac)]["lossless"] is True
        assert metas_by_path[str(f_flac)]["codec"] == "flac"
        assert metas_by_path[str(f_flac)]["bitrate"] > 0
        assert metas_by_path[str(f_flac)]["is_best"] is True

        assert metas_by_path[str(f_m4a)]["lossless"] is False
        assert metas_by_path[str(f_m4a)]["bitrate"] > 0
        assert metas_by_path[str(f_m4a)]["is_best"] is False

        # Media streaming endpoint returns 200 for allowed audio file
        r_media = client.get("/api/media", params={"path": str(f_flac)})
        assert r_media.status_code == 200
        assert len(r_media.content) > 0

    def test_ignored_sets_whitelist_endpoints(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        scan_dir = tmp_path / "ignore_scan"
        scan_dir.mkdir()
        payload = b"duplicate bytes for ignore set test " * 80
        f1 = scan_dir / "dup1.bin"
        f2 = scan_dir / "dup2.bin"
        f1.write_bytes(payload)
        f2.write_bytes(payload)

        assert client.post("/api/scan/start", json={"folders": [str(scan_dir)], "mode": "exact"}).status_code == 200
        _wait_for_scan_done(client)
        assert client.get("/api/results").json()["total_sets"] == 1

        # Ignore the set -> disappears from results & stats increments
        r_ign = client.post("/api/sets/ignore", json={"paths": [str(f1), str(f2)]})
        assert r_ign.status_code == 200
        assert r_ign.json()["ok"] is True
        assert r_ign.json()["ignored_count"] >= 1
        assert client.get("/api/results").json()["total_sets"] == 0

        r_stats = client.get("/api/sets/ignored/stats")
        assert r_stats.status_code == 200
        assert r_stats.json()["ignored_count"] >= 1

        # Clear ignored sets -> set reappears in results
        r_del = client.delete("/api/sets/ignored")
        assert r_del.status_code == 200
        assert r_del.json()["ok"] is True
        assert r_del.json()["removed"] >= 1
        assert client.get("/api/sets/ignored/stats").json()["ignored_count"] == 0
        assert client.get("/api/results").json()["total_sets"] == 1

    def test_preserve_earliest_date_on_process(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        scan_dir = tmp_path / "date_rescue"
        scan_dir.mkdir()
        payload = b"date rescue test content " * 100
        f_best = scan_dir / "best_newer.bin"
        f_dup = scan_dir / "dup_older.bin"
        f_best.write_bytes(payload)
        f_dup.write_bytes(payload)

        # Make duplicate older than BEST (use protected folder so f_best is guaranteed BEST)
        prot_dir = tmp_path / "date_rescue_prot"
        prot_dir.mkdir()
        # Note: _rescue_earliest_mtime skips protected files, so instead use unprotected folder
        # with an image pair where higher-res image has newer mtime and lower-res has older mtime!
        from PIL import Image, ImageDraw

        img_dir = tmp_path / "date_rescue_imgs"
        img_dir.mkdir()
        base = Image.new("RGB", (640, 640), (235, 235, 235))
        draw = ImageDraw.Draw(base)
        draw.rectangle([50, 50, 300, 300], fill=(20, 60, 180))
        draw.ellipse([250, 200, 550, 500], fill=(210, 40, 30))

        best_img = img_dir / "high_res_newer.png"
        dup_img = img_dir / "low_res_older.png"
        base.save(best_img, format="PNG")
        base.resize((128, 128), Image.Resampling.LANCZOS).save(dup_img, format="PNG")

        older_ts = 1_600_000_000.0
        newer_ts = 1_750_000_000.0
        os.utime(dup_img, (older_ts, older_ts))
        os.utime(best_img, (newer_ts, newer_ts))

        assert client.post(
            "/api/scan/start",
            json={"folders": [str(img_dir)], "mode": "similar", "similar_algo": "dHash", "threshold": 8},
        ).status_code == 200
        _wait_for_scan_done(client)

        res = client.get("/api/results").json()
        assert res["total_sets"] == 1
        metas_by_path = {m["path"]: m for m in res["sets"][0]["metas"]}
        assert metas_by_path[str(best_img)]["is_best"] is True
        assert metas_by_path[str(dup_img)]["is_best"] is False

        r_proc = client.post(
            "/api/actions/process",
            json={
                "paths": [str(dup_img)],
                "mode": "vault",
                "preserve_earliest_date": True,
            },
        )
        assert r_proc.status_code == 200
        assert r_proc.json()["processed"] == 1
        assert not dup_img.exists()
        assert best_img.exists()
        # Kept BEST file must have rescued the older mtime from the removed duplicate
        assert abs(os.path.getmtime(best_img) - older_ts) < 2.0


class TestWebApiV78Features:
    def test_models_includes_dinov2_and_device_fields(self, isolated_api_client):
        from backend.ai_embeddings import resolve_model_path

        if not (
            resolve_model_path("mobilenetv2-12.onnx")
            and resolve_model_path("dinov2-small-int8.onnx")
            and resolve_model_path("clip-vit-b32-vision-int8.onnx")
        ):
            pytest.skip("Vision ONNX models (MobileNetV2 / DINOv2 / CLIP) not installed")
        client, _ = isolated_api_client

        r_models = client.get("/api/models")
        assert r_models.status_code == 200
        data = r_models.json()
        by_name = {m["name"]: m for m in data["models"]}
        assert "mobilenetv2-12.onnx" in by_name
        assert "dinov2-small-int8.onnx" in by_name
        assert "clip-vit-b32-vision-int8.onnx" in by_name
        assert by_name["dinov2-small-int8.onnx"]["preset"] == "dinov2"
        assert by_name["dinov2-small-int8.onnx"]["size_mb"] > 0

        assert data["compute_device"] in ("auto", "cpu")
        assert isinstance(data["gpu_available"], bool)
        assert isinstance(data["active_provider"], str) and len(data["active_provider"]) > 0

    def test_models_device_endpoint(self, isolated_api_client):
        client, _ = isolated_api_client

        r_cpu = client.post("/api/models/device", json={"device": "cpu"})
        assert r_cpu.status_code == 200
        cpu_data = r_cpu.json()
        assert cpu_data["ok"] is True
        assert cpu_data["compute_device"] == "cpu"
        assert cpu_data["active_provider"] == "CPUExecutionProvider"

        r_auto = client.post("/api/models/device", json={"device": "auto"})
        assert r_auto.status_code == 200
        auto_data = r_auto.json()
        assert auto_data["ok"] is True
        assert auto_data["compute_device"] == "auto"

        r_bad = client.post("/api/models/device", json={"device": "cuda"})
        assert r_bad.status_code == 400

    def test_scan_start_ai_embedding_with_dinov2_cpu(self, isolated_api_client, synthetic_images_dir):
        from backend.ai_embeddings import resolve_model_path

        if not resolve_model_path("dinov2-small-int8.onnx"):
            pytest.skip("DINOv2 ONNX model not installed")
        client, _ = isolated_api_client
        root = str(synthetic_images_dir["root"])

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [root],
                "mode": "similar",
                "similar_algo": "AI-Embedding",
                "ai_model": "dinov2-small-int8.onnx",
                "compute_device": "cpu",
                "threshold": 10,
            },
        )
        assert r_start.status_code == 200
        assert r_start.json()["started"] is True

        status = _wait_for_scan_done(client, timeout=30.0)
        assert status["error"] is None
        assert status["mode"] == "similar"
        assert status["total_sets"] >= 1


class TestWebApiV79Settings:
    def test_settings_get_bootstrap_patch_and_reload_persistence(self, isolated_api_client, tmp_path):
        from backend.ai_embeddings import resolve_model_path

        if not resolve_model_path("dinov2-small-int8.onnx"):
            pytest.skip("DINOv2 ONNX model not installed")
        client, paths = isolated_api_client
        settings_file = paths["settings_file"]
        expected_keys = {
            "active_ai_model",
            "compute_device",
            "quarantine_path",
            "default_exclude_patterns",
            "preserve_earliest_date",
            "default_cleanup_action",
        }

        # GET /api/settings & GET /api/bootstrap return full settings dict
        r_get = client.get("/api/settings")
        assert r_get.status_code == 200
        assert expected_keys.issubset(r_get.json().keys())

        r_boot = client.get("/api/bootstrap")
        assert r_boot.status_code == 200
        assert expected_keys.issubset(r_boot.json()["settings"].keys())

        # PATCH /api/settings updates all fields and persists to settings.json
        q_dir = str(tmp_path / "my_quarantine")
        patch_payload = {
            "active_ai_model": "dinov2-small-int8.onnx",
            "compute_device": "cpu",
            "quarantine_path": q_dir,
            "default_exclude_patterns": "node_modules, *.tmp",
            "preserve_earliest_date": False,
            "default_cleanup_action": "vault",
        }
        r_patch = client.patch("/api/settings", json=patch_payload)
        assert r_patch.status_code == 200
        updated = r_patch.json()
        for k, v in patch_payload.items():
            assert updated[k] == v

        assert settings_file.is_file()
        disk_data = json.loads(settings_file.read_text(encoding="utf-8"))
        for k, v in patch_payload.items():
            assert disk_data[k] == v

        # A brand-new create_app() instance reloads the exact saved values on startup
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            reloaded = fresh_client.get("/api/settings").json()
            for k, v in patch_payload.items():
                assert reloaded[k] == v
            models_info = fresh_client.get("/api/models").json()
            assert models_info["active_model"] == "dinov2-small-int8.onnx"
            assert models_info["compute_device"] == "cpu"

    def test_models_select_and_device_persist_to_settings_json(self, isolated_api_client):
        from backend.ai_embeddings import resolve_model_path

        if not resolve_model_path("clip-vit-b32-vision-int8.onnx"):
            pytest.skip("CLIP Vision ONNX model not installed")
        client, paths = isolated_api_client
        settings_file = paths["settings_file"]

        r_sel = client.post(
            "/api/models/select",
            json={"model_name": "clip-vit-b32-vision-int8.onnx"},
        )
        assert r_sel.status_code == 200
        r_dev = client.post("/api/models/device", json={"device": "cpu"})
        assert r_dev.status_code == 200

        assert settings_file.is_file()
        saved = json.loads(settings_file.read_text(encoding="utf-8"))
        assert saved["active_ai_model"] == "clip-vit-b32-vision-int8.onnx"
        assert saved["compute_device"] == "cpu"

    def test_settings_patch_validation_errors(self, isolated_api_client):
        client, _ = isolated_api_client

        assert client.patch("/api/settings", json={"compute_device": "cuda"}).status_code == 400
        assert client.patch("/api/settings", json={"default_cleanup_action": "nuke"}).status_code == 400
        assert client.patch("/api/settings", json={"active_ai_model": "../evil.onnx"}).status_code == 400
        assert client.patch("/api/settings", json={"quarantine_path": r"C:\tmp\..\evil"}).status_code == 400
        assert client.patch("/api/settings", json={"active_ai_model": "nonexistent_model.onnx"}).status_code == 404


class TestWebApiV791Features:
    def test_window_and_ui_layout_settings_persistence_and_validation(self, isolated_api_client):
        client, paths = isolated_api_client
        settings_file = paths["settings_file"]

        patch_payload = {
            "window_width": 1600,
            "window_height": 960,
            "window_x": 120,
            "window_y": 80,
            "theme": "light",
            "inspector_width": 420,
            "sidebar_collapsed": True,
            "density": "compact",
        }
        r_patch = client.patch("/api/settings", json=patch_payload)
        assert r_patch.status_code == 200
        updated = r_patch.json()
        for k, v in patch_payload.items():
            assert updated[k] == v

        # Direct ctx.update_window_geometry(...) updates valid geometry and persists to disk
        client.app.state.ctx.update_window_geometry(width=1520, height=880, x=240, y=140)
        assert settings_file.is_file()
        disk_data = json.loads(settings_file.read_text(encoding="utf-8"))
        assert disk_data["window_width"] == 1520
        assert disk_data["window_height"] == 880
        assert disk_data["window_x"] == 240
        assert disk_data["window_y"] == 140
        assert disk_data["theme"] == "light"
        assert disk_data["inspector_width"] == 420
        assert disk_data["sidebar_collapsed"] is True
        assert disk_data["density"] == "compact"

        # Persistence across fresh create_app() restart
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            reloaded = fresh_client.get("/api/settings").json()
            assert reloaded["window_width"] == 1520
            assert reloaded["window_height"] == 880
            assert reloaded["window_x"] == 240
            assert reloaded["window_y"] == 140
            assert reloaded["theme"] == "light"
            assert reloaded["inspector_width"] == 420
            assert reloaded["sidebar_collapsed"] is True
            assert reloaded["density"] == "compact"

            # Validation errors -> 400
            assert fresh_client.patch("/api/settings", json={"window_width": 200}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"window_height": 300}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"window_x": -20000}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"window_y": 30000}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"inspector_width": 50}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"theme": "neon"}).status_code == 400
            assert fresh_client.patch("/api/settings", json={"density": "tiny"}).status_code == 400

    def test_single_instance_focus_endpoint_and_handoff(self, tmp_path, monkeypatch):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import socket
        import threading

        import config as config_mod
        import main_v7

        settings_file = tmp_path / "settings.json"
        lock_file = tmp_path / "instance.json"
        monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(lock_file))
        monkeypatch.setattr(main_v7, "INSTANCE_LOCK_FILE", str(lock_file))

        existing_folder = tmp_path / "handoff_photos"
        existing_folder.mkdir()
        missing_folder = tmp_path / "does_not_exist_dir"

        # 1. Endpoint tests with create_app(instance_token="secret123")
        app = create_app(instance_token="secret123")
        with TestClient(app) as client:
            r_empty = client.post(
                "/api/instance/focus",
                json={"folders": [str(existing_folder)], "token": ""},
            )
            assert r_empty.status_code == 403

            r_wrong = client.post(
                "/api/instance/focus",
                json={"folders": [str(existing_folder)], "token": "wrong_token"},
            )
            assert r_wrong.status_code == 403
            app_any: Any = client.app
            assert app_any.state.ctx.initial_folders == []

            r_ok = client.post(
                "/api/instance/focus",
                json={
                    "folders": [str(existing_folder), str(missing_folder)],
                    "token": "secret123",
                },
            )
            assert r_ok.status_code == 200
            assert r_ok.json() == {"ok": True, "focused": False, "added": 1, "reverse_image": None}
            norm_existing = os.path.normpath(os.path.abspath(str(existing_folder)))
            assert app_any.state.ctx.initial_folders == [norm_existing]
            assert client.get("/api/bootstrap").json()["initial_folders"] == [norm_existing]

        # 2. _try_handoff_to_running_instance with unreachable port -> False
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            closed_port = int(s.getsockname()[1])

        main_v7._write_instance_lock(
            host="127.0.0.1",
            port=closed_port,
            token="secret123",
            lock_file=str(lock_file),
        )
        assert lock_file.is_file()
        assert (
            main_v7._try_handoff_to_running_instance(
                [str(existing_folder)],
                lock_file=str(lock_file),
            )
            is False
        )

        # 3. _try_handoff_to_running_instance with real local Mini-HTTPServer -> True
        received_focus: list[dict] = []

        class _MiniHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def do_GET(self):
                if self.path == "/api/version":
                    body = json.dumps({"version": "9.5.0"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

            def do_POST(self):
                if self.path == "/api/instance/focus":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length)
                    data = json.loads(raw.decode("utf-8"))
                    if data.get("token") != "secret123":
                        self.send_response(403)
                        self.end_headers()
                        return
                    received_focus.append(data)
                    body = json.dumps({"ok": True, "added": len(data.get("folders", []))}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_response(404)
                    self.end_headers()

        httpd = HTTPServer(("127.0.0.1", 0), _MiniHandler)
        live_port = int(httpd.server_address[1])
        srv_thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        srv_thread.start()
        try:
            main_v7._write_instance_lock(
                host="127.0.0.1",
                port=live_port,
                token="secret123",
                lock_file=str(lock_file),
            )
            ok = main_v7._try_handoff_to_running_instance(
                [str(existing_folder)],
                lock_file=str(lock_file),
            )
            assert ok is True
            assert len(received_focus) == 1
            assert received_focus[0]["folders"] == [str(existing_folder)]
            assert received_focus[0]["token"] == "secret123"
        finally:
            httpd.shutdown()
            httpd.server_close()
            srv_thread.join(timeout=2.0)
            main_v7._cleanup_instance_lock(lock_file=str(lock_file))
        assert not lock_file.exists()


class TestWebApiV792Features:
    def test_rename_endpoint_undo_redo_case_collision_and_validation(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "rename_scan"
        scan_dir.mkdir()

        img = Image.new("RGB", (64, 64), (40, 120, 210))
        f_a = scan_dir / "a.jpg"
        f_b = scan_dir / "photo.jpg"
        img.save(f_a, format="JPEG")
        f_b.write_bytes(f_a.read_bytes())

        assert (
            client.post(
                "/api/scan/start",
                json={"folders": [str(scan_dir)], "mode": "exact"},
            ).status_code
            == 200
        )
        _wait_for_scan_done(client)

        # 1. Normal rename + full Undo/Redo cycle updating both disk and GET /api/results
        r_ren = client.post(
            "/api/actions/rename",
            json={"path": str(f_a), "new_name": "renamed.jpg"},
        )
        assert r_ren.status_code == 200
        ren_data = r_ren.json()
        renamed_path = scan_dir / "renamed.jpg"
        assert ren_data["ok"] is True
        assert ren_data["old_path"] == str(f_a)
        assert ren_data["new_path"] == str(renamed_path)
        assert ren_data["new_name"] == "renamed.jpg"
        assert ren_data["can_undo"] is True
        assert ren_data["can_redo"] is False
        assert not f_a.exists() and renamed_path.is_file()

        res_after_ren = client.get("/api/results").json()["sets"][0]["metas"]
        assert {m["path"] for m in res_after_ren} == {str(renamed_path), str(f_b)}

        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        undo_payload = r_undo.json()
        assert undo_payload["ok"] is True
        assert undo_payload["can_undo"] is False
        assert undo_payload["can_redo"] is True
        assert undo_payload["undo_label"] is None
        assert isinstance(undo_payload["redo_label"], str) and len(undo_payload["redo_label"]) > 0
        assert f_a.is_file() and not renamed_path.exists()
        res_after_undo = client.get("/api/results").json()["sets"][0]["metas"]
        assert {m["path"] for m in res_after_undo} == {str(f_a), str(f_b)}

        r_redo = client.post("/api/actions/redo")
        assert r_redo.status_code == 200
        redo_payload = r_redo.json()
        assert redo_payload["ok"] is True
        assert redo_payload["can_undo"] is True
        assert redo_payload["can_redo"] is False
        assert isinstance(redo_payload["undo_label"], str) and len(redo_payload["undo_label"]) > 0
        assert redo_payload["redo_label"] is None
        assert renamed_path.is_file() and not f_a.exists()
        res_after_redo = client.get("/api/results").json()["sets"][0]["metas"]
        assert {m["path"] for m in res_after_redo} == {str(renamed_path), str(f_b)}

        # 2. Automatic preservation of original extension when omitted ("holiday" -> "holiday.jpg")
        r_no_ext = client.post(
            "/api/actions/rename",
            json={"path": str(renamed_path), "new_name": "holiday"},
        )
        assert r_no_ext.status_code == 200
        holiday_path = scan_dir / "holiday.jpg"
        assert r_no_ext.json()["new_path"] == str(holiday_path)
        assert r_no_ext.json()["new_name"] == "holiday.jpg"
        assert holiday_path.is_file()

        # 3. Collision protection (-1 suffix when target already exists)
        r_coll = client.post(
            "/api/actions/rename",
            json={"path": str(holiday_path), "new_name": "photo.jpg"},
        )
        assert r_coll.status_code == 200
        coll_path = scan_dir / "photo-1.jpg"
        assert r_coll.json()["new_path"] == str(coll_path)
        assert r_coll.json()["new_name"] == "photo-1.jpg"
        assert coll_path.is_file() and f_b.is_file()

        # 4. Case-only rename on Windows (photo.jpg -> PHOTO.jpg)
        r_case = client.post(
            "/api/actions/rename",
            json={"path": str(f_b), "new_name": "PHOTO.jpg"},
        )
        assert r_case.status_code == 200
        assert r_case.json()["new_name"] == "PHOTO.jpg"
        assert "PHOTO.jpg" in os.listdir(scan_dir)
        assert "photo.jpg" not in os.listdir(scan_dir)

        # 5. Invalid filenames -> 400
        upper_photo = scan_dir / "PHOTO.jpg"
        for bad_name in (
            "",
            "   ",
            "../evil.jpg",
            "sub/file.jpg",
            "sub\\file.jpg",
            "CON.jpg",
            "NUL.txt",
            "COM1.png",
            "bad?name.jpg",
            "a:b.jpg",
        ):
            r_bad = client.post(
                "/api/actions/rename",
                json={"path": str(upper_photo), "new_name": bad_name},
            )
            assert r_bad.status_code == 400, f"Expected 400 for {bad_name!r}"

    def test_folders_validate_endpoint(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        dir_one = tmp_path / "photos_one"
        dir_two = tmp_path / "photos two"
        dir_one.mkdir()
        dir_two.mkdir()
        reg_file = tmp_path / "not_a_folder.txt"
        reg_file.write_text("file", encoding="utf-8")
        missing_dir = tmp_path / "missing_folder"

        resp = client.post(
            "/api/folders/validate",
            json={
                "paths": [
                    f'  "{dir_one}"  ',
                    f"'{dir_two}'",
                    str(dir_one),  # duplicate -> deduplicated
                    "   ",
                    f'"{missing_dir}"',
                    str(missing_dir),  # duplicate invalid -> deduplicated
                    str(reg_file),
                ]
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["valid"] == [
            os.path.normpath(str(dir_one)),
            os.path.normpath(str(dir_two)),
        ]
        assert data["invalid"] == [
            os.path.normpath(str(missing_dir)),
            os.path.normpath(str(reg_file)),
        ]

    def test_vault_list_enriched_thumbnail_and_empty_endpoint(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "vault_v792"
        scan_dir.mkdir()
        client.app.state.ctx.folders = [str(scan_dir)]

        img_file = scan_dir / "vault_pic.jpg"
        Image.new("RGB", (96, 96), (180, 60, 90)).save(img_file, format="JPEG")
        doc_file = scan_dir / "vault_notes.txt"
        doc_file.write_bytes(b"some duplicate notes " * 25)
        expected_total_bytes = img_file.stat().st_size + doc_file.stat().st_size

        r_move = client.post(
            "/api/actions/process",
            json={"paths": [str(img_file), str(doc_file)], "mode": "vault"},
        )
        assert r_move.status_code == 200
        assert r_move.json()["processed"] == 2

        r_vault = client.get("/api/vault")
        assert r_vault.status_code == 200
        vdata = r_vault.json()
        assert vdata["count"] == 2
        assert vdata["total_bytes"] == expected_total_bytes
        assert len(vdata["items"]) == 2

        by_orig = {item["original_path"]: item for item in vdata["items"]}
        img_item = by_orig[str(img_file)]
        doc_item = by_orig[str(doc_file)]
        assert img_item["is_media"] is True
        assert img_item["exists"] is True
        assert os.path.isfile(img_item["vault_path"])
        assert doc_item["is_media"] is False
        assert doc_item["exists"] is True
        assert os.path.isfile(doc_item["vault_path"])

        # Thumbnail endpoint serves 200 for image inside VAULT_DIR
        r_thumb = client.get(
            "/api/thumbnail",
            params={"path": img_item["vault_path"], "size": 96},
        )
        assert r_thumb.status_code == 200
        assert r_thumb.headers["content-type"].startswith("image/jpeg")
        assert len(r_thumb.content) > 0

        # Empty vault deletes all vaulted files and resets metadata
        r_empty = client.post("/api/vault/empty")
        assert r_empty.status_code == 200
        assert r_empty.json() == {
            "ok": True,
            "deleted": 2,
            "freed_bytes": expected_total_bytes,
        }
        assert not os.path.exists(img_item["vault_path"])
        assert not os.path.exists(doc_item["vault_path"])

        r_after = client.get("/api/vault")
        assert r_after.status_code == 200
        assert r_after.json() == {"items": [], "total_bytes": 0, "count": 0}


class TestWebApiV795Features:
    def test_diagnostics_endpoint_structure_and_licenses(self, isolated_api_client):
        client, _ = isolated_api_client
        resp = client.get("/api/diagnostics")
        assert resp.status_code == 200
        data = resp.json()

        assert data["app_version"] == APP_VERSION
        engines = data["engines"]
        raw_exts = set(engines["raw_extensions"])
        for ext in (".cr3", ".nrw", ".arw", ".nef", ".cr2"):
            assert ext in raw_exts

        storage = data["storage"]
        assert isinstance(storage["cache_entries"], int)
        assert isinstance(storage["cache_db_mb"], (int, float))
        assert isinstance(storage["vault_count"], int)
        assert isinstance(storage["vault_bytes"], int)

        licenses = data["licenses"]
        assert isinstance(licenses, list) and len(licenses) >= 4
        assert any("CLIP" in item["name"] and item["license"] == "MIT" for item in licenses)
        assert any("DINOv2" in item["name"] and item["license"] == "Apache-2.0" for item in licenses)
        assert any("MobileNetV2" in item["name"] and item["license"] == "Apache-2.0" for item in licenses)
        assert any("FFmpeg" in item["name"] and "LGPL" in item["license"] for item in licenses)

        assert isinstance(data["text"], str) and len(data["text"].strip()) > 0
        assert APP_VERSION in data["text"]

    def test_raw_extensions_coverage(self):
        from utils.image_io import is_raw_path

        for ext in (".cr3", ".nrw", ".srf", ".sr2", ".crw", ".raf", ".pef"):
            assert is_raw_path(f"camera_shot{ext}") is True
            assert is_raw_path(f"CAMERA_SHOT{ext.upper()}") is True

        for non_raw in ("photo.jpg", "image.png", "notes.txt", ""):
            assert is_raw_path(non_raw) is False

    def test_v8_forward_compatibility_unknown_settings_key(self, tmp_path, monkeypatch):
        vault_dir = tmp_path / "vault"
        vault_meta = vault_dir / "metadata.json"
        exports_dir = tmp_path / "exports"
        profiles_dir = tmp_path / "profiles"
        sessions_dir = tmp_path / "sessions"
        last_session_file = sessions_dir / "last_session.json"
        settings_file = tmp_path / "settings.json"
        instance_lock_file = tmp_path / "instance.json"
        log_file = tmp_path / "app.log"

        monkeypatch.setattr(server_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(server_mod, "VAULT_METADATA", str(vault_meta))
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))
        monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))
        monkeypatch.setattr(server_mod, "PROFILES_DIR", str(profiles_dir))
        monkeypatch.setattr(server_mod, "SESSIONS_DIR", str(sessions_dir))
        monkeypatch.setattr(server_mod, "LAST_SESSION_FILE", str(last_session_file))
        monkeypatch.setattr(server_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(config_mod, "SETTINGS_FILE", str(settings_file))
        monkeypatch.setattr(config_mod, "INSTANCE_LOCK_FILE", str(instance_lock_file))
        monkeypatch.setattr(server_mod, "LOG_FILE", str(log_file))
        monkeypatch.setattr(config_mod, "LOG_FILE", str(log_file))

        settings_file.write_text(
            json.dumps(
                {
                    "compute_device": "cpu",
                    "v8_text_search_model": "siglip2",
                    "v8_future_nested": {"enabled": True, "version": 8},
                }
            ),
            encoding="utf-8",
        )

        app = create_app()
        with TestClient(app) as client:
            r_get = client.get("/api/settings")
            assert r_get.status_code == 200
            get_data = r_get.json()
            assert get_data["compute_device"] == "cpu"

            r_patch = client.patch("/api/settings", json={"compute_device": "auto"})
            assert r_patch.status_code == 200
            patch_data = r_patch.json()
            assert patch_data["compute_device"] == "auto"


class TestWebApiV8Phase1Features:
    def test_archive_health_check_zero_byte_and_corrupt_image(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "health_scan"
        scan_dir.mkdir()

        empty_txt = scan_dir / "empty.txt"
        empty_txt.write_bytes(b"")
        empty_jpg = scan_dir / "empty.jpg"
        empty_jpg.write_bytes(b"")
        corrupt_jpg = scan_dir / "corrupt.jpg"
        corrupt_jpg.write_bytes(b"not-a-valid-jpeg-header-bytes-1234567890")
        valid_a = scan_dir / "valid_a.jpg"
        valid_b = scan_dir / "valid_b.jpg"
        Image.new("RGB", (64, 64), (40, 120, 200)).save(valid_a, format="JPEG")
        valid_b.write_bytes(valid_a.read_bytes())

        # 1. Exact scan detects 0-byte files
        r_exact = client.post(
            "/api/scan/start",
            json={"folders": [str(scan_dir)], "mode": "exact"},
        )
        assert r_exact.status_code == 200
        _wait_for_scan_done(client)

        r_status_exact = client.get("/api/status")
        assert r_status_exact.status_code == 200
        assert r_status_exact.json()["health_issue_count"] >= 2

        r_dash_exact = client.get("/api/dashboard")
        assert r_dash_exact.status_code == 200
        dash_exact = r_dash_exact.json()
        assert dash_exact["health_issue_count"] == len(dash_exact["health_issues"])
        zero_names = {
            item["name"]
            for item in dash_exact["health_issues"]
            if item["reason"] == "zero_byte"
        }
        assert "empty.txt" in zero_names
        assert "empty.jpg" in zero_names

        # 2. Similar scan detects both 0-byte and corrupt image files
        r_sim = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 8,
            },
        )
        assert r_sim.status_code == 200
        _wait_for_scan_done(client)

        r_status = client.get("/api/status")
        assert r_status.status_code == 200
        status_data = r_status.json()
        assert status_data["health_issue_count"] >= 3

        r_dash = client.get("/api/dashboard")
        assert r_dash.status_code == 200
        dash_data = r_dash.json()
        assert dash_data["health_issue_count"] == len(dash_data["health_issues"])
        dash_reasons = {(i["name"], i["reason"]) for i in dash_data["health_issues"]}
        assert ("empty.jpg", "zero_byte") in dash_reasons
        assert ("corrupt.jpg", "corrupt_image") in dash_reasons

        r_res = client.get("/api/results")
        assert r_res.status_code == 200
        res_data = r_res.json()
        assert res_data["health_issue_count"] == len(res_data["health_issues"])
        res_reasons = {(i["name"], i["reason"]) for i in res_data["health_issues"]}
        assert ("empty.jpg", "zero_byte") in res_reasons
        assert ("corrupt.jpg", "corrupt_image") in res_reasons

    def test_recent_folders_and_phase1_settings_persistence(
        self, isolated_api_client, tmp_path
    ):
        client, _paths = isolated_api_client

        # Create 12 folders and scan them (with duplicates) -> deduped & capped at 10
        folders = []
        for idx in range(12):
            d = tmp_path / f"recent_dir_{idx:02d}"
            d.mkdir()
            (d / "sample.txt").write_text(f"data-{idx}", encoding="utf-8")
            folders.append(os.path.normpath(str(d)))

        # Scan first 6 folders in one call, then next 6, then re-scan folders[2] to verify deduplication
        for batch in (folders[:6], folders[6:12], [folders[2]]):
            r_start = client.post(
                "/api/scan/start",
                json={"folders": batch, "mode": "exact"},
            )
            assert r_start.status_code == 200
            _wait_for_scan_done(client)

        r_settings = client.get("/api/settings")
        assert r_settings.status_code == 200
        recent = r_settings.json()["recent_folders"]
        assert len(recent) == 10
        assert len({os.path.normcase(p) for p in recent}) == 10
        # Most recently scanned folder is first
        assert os.path.normcase(recent[0]) == os.path.normcase(folders[2])

        # PATCH Phase 1 settings and clear recent_folders
        r_patch = client.patch(
            "/api/settings",
            json={
                "ignore_raw_jpeg_pairs": False,
                "sync_xmp_sidecars": False,
                "recent_folders": [],
            },
        )
        assert r_patch.status_code == 200
        patched = r_patch.json()
        assert patched["ignore_raw_jpeg_pairs"] is False
        assert patched["sync_xmp_sidecars"] is False
        assert patched["recent_folders"] == []

        # Verify persistence across fresh app instance (same monkeypatched SETTINGS_FILE)
        fresh_app = create_app()
        with TestClient(fresh_app) as fresh_client:
            persisted = fresh_client.get("/api/settings").json()
            assert persisted["ignore_raw_jpeg_pairs"] is False
            assert persisted["sync_xmp_sidecars"] is False
            assert persisted["recent_folders"] == []

            r_toggle_on = fresh_client.patch(
                "/api/settings",
                json={"ignore_raw_jpeg_pairs": True, "sync_xmp_sidecars": True},
            )
            assert r_toggle_on.status_code == 200
            assert r_toggle_on.json()["ignore_raw_jpeg_pairs"] is True
            assert r_toggle_on.json()["sync_xmp_sidecars"] is True


class TestWebApiV8Phase2Features:
    @staticmethod
    def _create_distinct_test_images(ref_path, diff_path):
        from PIL import Image, ImageDraw

        # Pattern A: asymmetric high-contrast geometric scene (distinct dHash + CNN embedding)
        img_a = Image.new("RGB", (256, 256), (245, 245, 250))
        draw_a = ImageDraw.Draw(img_a)
        draw_a.rectangle([0, 0, 128, 256], fill=(15, 35, 95))
        draw_a.ellipse([140, 20, 240, 120], fill=(230, 80, 30))
        draw_a.polygon([(20, 230), (110, 40), (220, 230)], fill=(30, 180, 110))
        img_a.save(ref_path, format="PNG")

        # Pattern B: completely different inverted/striped checkerboard scene
        img_b = Image.new("RGB", (256, 256), (20, 15, 15))
        draw_b = ImageDraw.Draw(img_b)
        for y in range(0, 256, 32):
            for x in range(0, 256, 32):
                if ((x // 32) + (y // 32)) % 2 == 0:
                    draw_b.rectangle([x, y, x + 31, y + 31], fill=(240, 220, 40))
        img_b.save(diff_path, format="PNG")

    def test_images_validate_endpoint(self, isolated_api_client, tmp_path):
        from PIL import Image

        client, _ = isolated_api_client
        valid_img = tmp_path / "reference photo.png"
        Image.new("RGB", (64, 64), (40, 120, 200)).save(valid_img, format="PNG")
        non_img = tmp_path / "readme.txt"
        non_img.write_text("not an image", encoding="utf-8")
        missing_img = tmp_path / "does_not_exist.jpg"

        # Plain valid image path
        r_plain = client.post("/api/images/validate", json={"path": str(valid_img)})
        assert r_plain.status_code == 200
        d_plain = r_plain.json()
        assert d_plain["valid"] is True
        assert d_plain["path"] == os.path.normpath(str(valid_img))
        assert d_plain["name"] == "reference photo.png"

        # Valid image wrapped in outer quotes & whitespace
        r_quoted = client.post("/api/images/validate", json={"path": f'  "{valid_img}"  '})
        assert r_quoted.status_code == 200
        d_quoted = r_quoted.json()
        assert d_quoted["valid"] is True
        assert d_quoted["path"] == os.path.normpath(str(valid_img))
        assert d_quoted["name"] == "reference photo.png"

        # Non-existent file -> valid: False
        r_missing = client.post("/api/images/validate", json={"path": str(missing_img)})
        assert r_missing.status_code == 200
        assert r_missing.json()["valid"] is False

        # Non-image (.txt) -> valid: False
        r_txt = client.post("/api/images/validate", json={"path": str(non_img)})
        assert r_txt.status_code == 200
        assert r_txt.json()["valid"] is False

    def test_reverse_scan_rejects_missing_or_invalid_query_image(
        self, isolated_api_client, tmp_path
    ):
        client, _ = isolated_api_client
        target_dir = tmp_path / "target"
        target_dir.mkdir()
        non_img = tmp_path / "notes.txt"
        non_img.write_text("hello", encoding="utf-8")
        missing_img = tmp_path / "missing.png"

        # Missing query_image_path -> 400
        r_none = client.post(
            "/api/scan/start",
            json={"folders": [str(target_dir)], "mode": "reverse"},
        )
        assert r_none.status_code == 400

        # Non-existent query_image_path -> 400
        r_missing = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "query_image_path": str(missing_img),
            },
        )
        assert r_missing.status_code == 400

        # Non-image query_image_path -> 400
        r_txt = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "query_image_path": str(non_img),
            },
        )
        assert r_txt.status_code == 400

    def test_reverse_scan_end_to_end_dhash_and_ai_embedding(
        self, isolated_api_client, tmp_path
    ):
        client, _ = isolated_api_client

        # Reference image lives OUTSIDE the scanned target folder
        ref_dir = tmp_path / "external_ref"
        target_dir = tmp_path / "archive_target"
        ref_dir.mkdir()
        target_dir.mkdir()

        query_img = ref_dir / "query_ref.png"
        diff_img = target_dir / "different.png"
        self._create_distinct_test_images(query_img, diff_img)

        match_img = target_dir / "match_copy.png"
        match_img.write_bytes(query_img.read_bytes())

        norm_query = os.path.normpath(str(query_img))
        norm_match = os.path.normpath(str(match_img))
        norm_diff = os.path.normpath(str(diff_img))

        # 1. End-to-end reverse scan with dHash
        r_dhash = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "similar_algo": "dHash",
                "threshold": 8,
                "query_image_path": str(query_img),
            },
        )
        assert r_dhash.status_code == 200
        status_dhash = _wait_for_scan_done(client)
        assert status_dhash["mode"] == "reverse"
        assert status_dhash["error"] is None
        assert status_dhash["total_sets"] == 1

        res_dhash = client.get("/api/results").json()
        assert res_dhash["mode"] == "reverse"
        assert res_dhash["query_image"]["path"] == norm_query
        assert res_dhash["query_image"]["name"] == "query_ref.png"
        assert res_dhash["total_sets"] == 1
        assert len(res_dhash["sets"]) == 1

        metas = res_dhash["sets"][0]["metas"]
        assert len(metas) == 2
        q_meta = metas[0]
        assert q_meta["path"] == norm_query
        assert q_meta["is_query"] is True
        assert q_meta["is_best"] is True
        assert q_meta["is_protected"] is True
        assert q_meta["similarity"] == 100.0
        assert metas[1]["path"] == norm_match
        assert not metas[1].get("is_query", False)
        assert all(m["path"] != norm_diff for m in metas)

        # Thumbnail and full-res image endpoints must serve 200 for the external reference image
        r_thumb = client.get("/api/thumbnail", params={"path": str(query_img), "size": 64})
        assert r_thumb.status_code == 200
        assert r_thumb.headers["content-type"].startswith("image/jpeg")
        assert len(r_thumb.content) > 0

        r_img = client.get("/api/image", params={"path": str(query_img), "max_dim": 400})
        assert r_img.status_code == 200
        assert r_img.headers["content-type"].startswith("image/jpeg")
        assert len(r_img.content) > 0

        # 2. Query image located INSIDE target folder must not duplicate itself in hits
        r_self = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "similar_algo": "dHash",
                "threshold": 8,
                "query_image_path": str(match_img),
            },
        )
        assert r_self.status_code == 200
        _wait_for_scan_done(client)
        res_self = client.get("/api/results").json()
        assert res_self["mode"] == "reverse"
        # No other matching file in target_dir besides match_img itself -> 0 hit sets
        for s in res_self["sets"]:
            hit_paths = [m["path"] for m in s["metas"][1:]]
            assert norm_match not in hit_paths

        # 3. End-to-end reverse scan with AI-Embedding (explicit CPU device for sandbox)
        r_ai = client.post(
            "/api/scan/start",
            json={
                "folders": [str(target_dir)],
                "mode": "reverse",
                "similar_algo": "AI-Embedding",
                "compute_device": "cpu",
                "threshold": 8,
                "query_image_path": str(query_img),
            },
        )
        assert r_ai.status_code == 200
        status_ai = _wait_for_scan_done(client, timeout=30.0)
        assert status_ai["mode"] == "reverse"
        assert status_ai["error"] is None
        assert status_ai["total_sets"] == 1

        res_ai = client.get("/api/results").json()
        assert res_ai["mode"] == "reverse"
        assert res_ai["query_image"]["path"] == norm_query
        assert res_ai["query_image"]["name"] == "query_ref.png"
        ai_metas = res_ai["sets"][0]["metas"]
        assert len(ai_metas) == 2
        assert ai_metas[0]["path"] == norm_query
        assert ai_metas[0]["is_query"] is True
        assert ai_metas[0]["is_best"] is True
        assert ai_metas[0]["is_protected"] is True
        assert ai_metas[0]["similarity"] == 100.0
        assert ai_metas[1]["path"] == norm_match
        assert all(m["path"] != norm_diff for m in ai_metas)


class TestWebApiV8Phase3KeywordSearchAndModels:
    def test_text_search_translation_encoder_and_registry(self, monkeypatch):
        import numpy as np

        from backend.ai_embeddings import list_available_models
        from backend.text_search import (
            TEXT_ENCODER_REGISTRY,
            BaseTextEncoder,
            ClipTextEncoder,
            get_text_encoder,
            register_text_encoder,
            translate_query_de_to_en,
        )

        # 1. DE -> EN dictionary translation
        translated_de, was_de = translate_query_de_to_en("Strand, Eimer, Sonnenuntergang")
        assert was_de is True
        low_de = translated_de.lower()
        assert "beach" in low_de
        assert "bucket" in low_de
        assert "sunset" in low_de

        translated_en, was_en = translate_query_de_to_en("red car")
        assert was_en is False
        assert translated_en == "red car"

        # 2. CLIP Text Encoder embedding shape, dtype, and L2 norm (when ONNX model installed)
        encoder = ClipTextEncoder()
        try:
            if encoder.is_ready():
                vec = encoder.encode_query("Strand, Sonnenuntergang")
                assert isinstance(vec, np.ndarray)
                assert vec.shape == (512,)
                assert vec.dtype == np.float32
                assert abs(float(np.linalg.norm(vec)) - 1.0) < 1e-4
        finally:
            encoder.close()

        # 3. Vision model dropdown excludes text encoder
        vision_model_names = [m["name"] for m in list_available_models()]
        assert "clip-vit-b32-text-int8.onnx" not in vision_model_names

        # 4. Pluggable BaseTextEncoder / register_text_encoder registry
        class _DummyMultilingualEncoder(BaseTextEncoder):
            encoder_id = "dummy-multilingual-test"
            display_name = "Dummy Multilingual"
            language_mode = "multilingual"
            paired_vision_model = "clip-vit-b32-vision-int8.onnx"
            embedding_dim = 512

            def is_ready(self) -> bool:
                return True

            def encode_query_with_meta(self, query: str):
                v = np.zeros((512,), dtype=np.float32)
                v[0] = 1.0
                return v, {
                    "query": query,
                    "translated_query": query,
                    "was_translated": False,
                    "encoder": self.encoder_id,
                    "language_mode": self.language_mode,
                }

        monkeypatch.setitem(TEXT_ENCODER_REGISTRY, "dummy-multilingual-test", _DummyMultilingualEncoder)
        register_text_encoder("dummy-multilingual-test", _DummyMultilingualEncoder)
        inst = get_text_encoder("dummy-multilingual-test")
        assert isinstance(inst, _DummyMultilingualEncoder)
        assert inst.is_ready() is True
        v_multi, meta_multi = inst.encode_query_with_meta("Strand bei Sonnenuntergang")
        assert v_multi.shape == (512,)
        assert v_multi.dtype == np.float32
        assert meta_multi["language_mode"] == "multilingual"
        assert meta_multi["was_translated"] is False

    def test_keyword_scan_validation_and_end_to_end(self, isolated_api_client, tmp_path):
        from backend.text_search import is_text_search_ready

        if not is_text_search_ready():
            pytest.skip("CLIP text/vision ONNX models not installed")
        from PIL import Image

        client, _ = isolated_api_client
        img_dir = tmp_path / "keyword_photos"
        img_dir.mkdir()

        # Create synthetic test images
        beach_img = img_dir / "beach_scene.jpg"
        sky = Image.new("RGB", (128, 128), (65, 165, 240))
        for y in range(72, 128):
            for x in range(128):
                sky.putpixel((x, y), (235, 205, 140))
        sky.save(beach_img, format="JPEG")

        dark_img = img_dir / "dark_room.jpg"
        Image.new("RGB", (128, 128), (15, 15, 20)).save(dark_img, format="JPEG")

        # Empty / missing query_text -> HTTP 400
        for bad_query in ("", "   ", None):
            r_bad = client.post(
                "/api/scan/start",
                json={
                    "folders": [str(img_dir)],
                    "mode": "keywords",
                    "query_text": bad_query,
                    "compute_device": "cpu",
                },
            )
            assert r_bad.status_code == 400

        # End-to-end keyword scan on CPU
        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(img_dir)],
                "mode": "keywords",
                "query_text": "Strand",
                "keyword_sensitivity": "broad",
                "compute_device": "cpu",
            },
        )
        assert r_start.status_code == 200
        assert r_start.json()["started"] is True

        status = _wait_for_scan_done(client, timeout=30.0)
        assert status["mode"] == "keywords"
        assert status["error"] is None

        r_res = client.get("/api/results")
        assert r_res.status_code == 200
        data = r_res.json()
        assert data["mode"] == "keywords"
        kw_info = data["keyword_search"]
        assert isinstance(kw_info, dict)
        assert kw_info["query"] == "Strand"
        assert kw_info["was_translated"] is True
        assert "beach" in kw_info["translated_query"].lower()

    def test_model_catalog_and_manager_guards(self, isolated_api_client):
        client, _ = isolated_api_client

        # Catalog returns all 8 allowlisted entries (incl. SFace, World Map GeoJSON & SigLIP 2)
        r_cat = client.get("/api/models/catalog")
        assert r_cat.status_code == 200
        models = r_cat.json()["models"]
        assert len(models) == 8
        by_id = {m["id"]: m for m in models}
        assert set(by_id.keys()) == {
            "mobilenetv2-12",
            "dinov2-small-int8",
            "clip-vit-b32-vision-int8",
            "clip-vit-b32-text-int8",
            "face-culling-onnx",
            "face-identity-sface",
            "world-map-geojson",
            "siglip2-base-multilingual",
        }
        assert isinstance(by_id["clip-vit-b32-text-int8"]["installed"], bool)
        assert by_id["face-culling-onnx"]["kind"] == "face"
        assert by_id["siglip2-base-multilingual"]["kind"] == "multilingual"

        # Delete core model or unknown model -> HTTP 400
        assert client.post("/api/models/delete", json={"model_id": "mobilenetv2-12"}).status_code == 400
        assert client.post("/api/models/delete", json={"model_id": "nonexistent-model"}).status_code == 400

        # Download unknown model -> HTTP 400
        assert client.post("/api/models/download", json={"model_id": "nonexistent-model"}).status_code == 400

    def test_scan_mode_transitions_keywords_similar_exact_and_space_file_types(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "mode_transitions"
        scan_dir.mkdir()
        img1 = scan_dir / "photo_a.jpg"
        img2 = scan_dir / "photo_b.jpg"
        Image.new("RGB", (64, 64), (190, 120, 70)).save(img1, format="JPEG")
        img2.write_bytes(img1.read_bytes())

        # 1. Static asset Cache-Control prevents stale WebView2 JS caching
        r_js = client.get("/static/app.js")
        assert r_js.status_code == 200
        assert "no-cache" in r_js.headers.get("cache-control", "")

        # 2. Keywords -> Similar (with keyword_sensitivity=None) -> Exact (with space-separated file_types)
        r_kw = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "keywords",
                "query_text": "Strand",
                "keyword_sensitivity": "broad",
                "compute_device": "cpu",
            },
        )
        assert r_kw.status_code == 200
        assert _wait_for_scan_done(client)["scanning"] is False

        r_sim = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 5,
                "keyword_sensitivity": None,
            },
        )
        assert r_sim.status_code == 200
        assert _wait_for_scan_done(client)["scanning"] is False
        sim_res = client.get("/api/results?all=true").json()
        assert sim_res["mode"] == "similar"
        assert sim_res["total_sets"] == 1

        r_ex = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "exact",
                "exact_algo": "xxHash",
                "file_types": ".jpg .png",
                "keyword_sensitivity": None,
            },
        )
        assert r_ex.status_code == 200
        assert _wait_for_scan_done(client)["scanning"] is False
        ex_res = client.get("/api/results?all=true").json()
        assert ex_res["mode"] == "exact"
        assert ex_res["total_sets"] == 1


def _build_synthetic_lrcat(
    lrcat_path,
    root_folder: str,
    rel_folder: str,
    entries: list[dict],
) -> None:
    """Creates a minimal synthetic Lightroom Classic (.lrcat) SQLite database."""
    conn = sqlite3.connect(str(lrcat_path))
    try:
        cur = conn.cursor()
        cur.execute(
            "CREATE TABLE AgLibraryRootFolder (id_local INTEGER PRIMARY KEY, absolutePath TEXT)"
        )
        cur.execute(
            "CREATE TABLE AgLibraryFolder (id_local INTEGER PRIMARY KEY, rootFolder INTEGER, pathFromRoot TEXT)"
        )
        cur.execute(
            "CREATE TABLE AgLibraryFile (id_local INTEGER PRIMARY KEY, folder INTEGER, baseName TEXT, extension TEXT)"
        )
        cur.execute(
            "CREATE TABLE Adobe_images (id_local INTEGER PRIMARY KEY, rootFile INTEGER, rating REAL, pick REAL, colorLabels TEXT, copyName TEXT)"
        )
        cur.execute(
            "CREATE TABLE Adobe_libraryImageDevelopHistoryStep (id_local INTEGER PRIMARY KEY, image INTEGER, name TEXT)"
        )
        cur.execute(
            "CREATE TABLE AgLibraryCollectionImage (id_local INTEGER PRIMARY KEY, collection INTEGER, image INTEGER)"
        )
        cur.execute(
            "CREATE TABLE AgLibraryPublishedCollectionImage (id_local INTEGER PRIMARY KEY, collection INTEGER, image INTEGER)"
        )

        root_ids: dict[str, int] = {root_folder: 1}
        folder_ids: dict[tuple[int, str], int] = {(1, rel_folder): 10}
        next_root_id = 2
        next_folder_id = 11

        cur.execute("INSERT INTO AgLibraryRootFolder (id_local, absolutePath) VALUES (1, ?)", (root_folder,))
        cur.execute(
            "INSERT INTO AgLibraryFolder (id_local, rootFolder, pathFromRoot) VALUES (10, 1, ?)",
            (rel_folder,),
        )

        step_id = 1000
        coll_img_id = 2000
        pub_img_id = 3000
        for idx, item in enumerate(entries, start=1):
            item_root = item.get("root_folder", root_folder)
            item_rel = item.get("rel_folder", rel_folder)
            if item_root not in root_ids:
                root_ids[item_root] = next_root_id
                cur.execute(
                    "INSERT INTO AgLibraryRootFolder (id_local, absolutePath) VALUES (?, ?)",
                    (next_root_id, item_root),
                )
                next_root_id += 1
            r_id = root_ids[item_root]
            if (r_id, item_rel) not in folder_ids:
                folder_ids[(r_id, item_rel)] = next_folder_id
                cur.execute(
                    "INSERT INTO AgLibraryFolder (id_local, rootFolder, pathFromRoot) VALUES (?, ?, ?)",
                    (next_folder_id, r_id, item_rel),
                )
                next_folder_id += 1
            f_id = folder_ids[(r_id, item_rel)]

            file_id = 100 + idx
            img_id = 200 + idx
            cur.execute(
                "INSERT INTO AgLibraryFile (id_local, folder, baseName, extension) VALUES (?, ?, ?, ?)",
                (file_id, f_id, item["baseName"], item["extension"]),
            )
            cur.execute(
                "INSERT INTO Adobe_images (id_local, rootFile, rating, pick, colorLabels, copyName) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    img_id,
                    file_id,
                    item.get("rating", 0),
                    item.get("pick", 0),
                    item.get("colorLabels", ""),
                    item.get("copyName", ""),
                ),
            )
            if item.get("edited"):
                step_id += 1
                cur.execute(
                    "INSERT INTO Adobe_libraryImageDevelopHistoryStep (id_local, image, name) VALUES (?, ?, ?)",
                    (step_id, img_id, "Exposure +0.50"),
                )
            for c_idx in range(int(item.get("collections", 0) or 0)):
                coll_img_id += 1
                cur.execute(
                    "INSERT INTO AgLibraryCollectionImage (id_local, collection, image) VALUES (?, ?, ?)",
                    (coll_img_id, 500 + c_idx, img_id),
                )
            if item.get("published"):
                pub_img_id += 1
                cur.execute(
                    "INSERT INTO AgLibraryPublishedCollectionImage (id_local, collection, image) VALUES (?, ?, ?)",
                    (pub_img_id, 900, img_id),
                )
        conn.commit()
    finally:
        conn.close()


class TestWebApiV8FinalFeatures:
    def test_quick_win_1_clean_original_filename_tiebreaker(self, isolated_api_client, tmp_path):
        from PIL import Image
        from backend.quality_utils import is_copy_like_filename

        for copy_name in (
            "DSC_8525 - Copy.JPG",
            "Foto - Kopie.jpg",
            "IMG_1 (1).jpg",
            "Copy of pic.png",
        ):
            assert is_copy_like_filename(copy_name) is True
        assert is_copy_like_filename("DSC_8525.JPG") is False

        client, _ = isolated_api_client
        scan_dir = tmp_path / "clean_name_tiebreak"
        scan_dir.mkdir()

        orig_path = scan_dir / "DSC_8525.JPG"
        copy_path = scan_dir / "DSC_8525 - Copy.JPG"
        Image.new("RGB", (96, 96), (40, 110, 180)).save(orig_path, format="JPEG", quality=92)
        copy_path.write_bytes(orig_path.read_bytes())

        r_start = client.post(
            "/api/scan/start",
            json={"folders": [str(scan_dir)], "mode": "exact", "exact_algo": "xxHash"},
        )
        assert r_start.status_code == 200
        _wait_for_scan_done(client)

        res = client.get("/api/results", params={"all": "true"}).json()
        assert res["total_sets"] == 1
        metas = res["sets"][0]["metas"]
        by_name = {m["name"]: m for m in metas}
        assert by_name["DSC_8525.JPG"]["is_best"] is True
        assert by_name["DSC_8525.JPG"]["is_copy_name"] is False
        assert by_name["DSC_8525 - Copy.JPG"]["is_best"] is False
        assert by_name["DSC_8525 - Copy.JPG"]["is_copy_name"] is True

    def test_quick_win_3_is_blurry_detection(self, isolated_api_client, tmp_path):
        from PIL import Image, ImageDraw, ImageFilter

        client, _ = isolated_api_client
        scan_dir = tmp_path / "blurry_detect"
        scan_dir.mkdir()

        # High-frequency geometric pattern with strong edges (sharpness >> 50.0)
        sharp_img = Image.new("RGB", (256, 256), (25, 35, 50))
        draw = ImageDraw.Draw(sharp_img)
        for x in range(0, 256, 8):
            draw.rectangle([x, 0, x + 3, 255], fill=(235, 240, 245))
        for y in range(0, 256, 16):
            draw.rectangle([0, y, 255, y + 4], fill=(220, 60, 40))

        blurry_img = sharp_img.filter(ImageFilter.GaussianBlur(radius=4.5))

        sharp_path = scan_dir / "shot_sharp.png"
        blurry_path = scan_dir / "shot_blurry.png"
        sharp_img.save(sharp_path, format="PNG")
        blurry_img.save(blurry_path, format="PNG")

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 16,
            },
        )
        assert r_start.status_code == 200
        _wait_for_scan_done(client)

        res = client.get("/api/results", params={"all": "true"}).json()
        assert res["total_sets"] == 1
        by_name = {m["name"]: m for m in res["sets"][0]["metas"]}
        sharp_meta = by_name["shot_sharp.png"]
        blurry_meta = by_name["shot_blurry.png"]

        assert sharp_meta["is_best"] is True
        assert sharp_meta["sharpness"] >= 50.0
        assert sharp_meta["is_blurry"] is False

        assert blurry_meta["is_best"] is False
        assert 0.0 < blurry_meta["sharpness"] < (sharp_meta["sharpness"] * 0.40)
        assert blurry_meta["is_blurry"] is True

    def test_quick_win_4_gps_exif_extraction(self, tmp_path):
        from PIL import Image
        from PIL.TiffImagePlugin import IFDRational
        from backend.quality_utils import extract_exif_summary

        # 1. JPEG with synthetic Munich GPS EXIF (48.137154 N, 11.576124 E)
        gps_path = tmp_path / "munich_gps.jpg"
        img = Image.new("RGB", (64, 64), (70, 130, 180))
        exif = Image.Exif()
        exif[0x8825] = {
            1: "N",
            2: (IFDRational(48, 1), IFDRational(8, 1), IFDRational(137544, 10000)),
            3: "E",
            4: (IFDRational(11, 1), IFDRational(34, 1), IFDRational(340464, 10000)),
        }
        img.save(gps_path, format="JPEG", exif=exif)

        summary_gps = extract_exif_summary(str(gps_path))
        assert summary_gps["has_exif"] is True
        assert summary_gps["gps_lat"] == pytest.approx(48.137154, abs=1e-5)
        assert summary_gps["gps_lon"] == pytest.approx(11.576124, abs=1e-5)
        assert summary_gps["gps_text"] == f"{summary_gps['gps_lat']:.6f}, {summary_gps['gps_lon']:.6f}"

        # 2. JPEG without GPS EXIF -> gps fields are None
        no_gps_path = tmp_path / "no_gps.jpg"
        Image.new("RGB", (64, 64), (100, 100, 100)).save(no_gps_path, format="JPEG")
        summary_no_gps = extract_exif_summary(str(no_gps_path))
        assert summary_no_gps["gps_lat"] is None
        assert summary_no_gps["gps_lon"] is None
        assert summary_no_gps["gps_text"] is None

    def test_phase4_lightroom_readonly_bridge_and_lua_plugin(self, isolated_api_client, tmp_path):
        from PIL import Image

        client, paths = isolated_api_client
        photos_dir = tmp_path / "lr_photos"
        photos_dir.mkdir()

        # Byte-identical pair; rated photo has a copy-like filename to prove LR metadata wins
        unrated_path = photos_dir / "IMG_1001.JPG"
        rated_path = photos_dir / "IMG_1001 - Copy.JPG"
        Image.new("RGB", (96, 96), (90, 160, 110)).save(unrated_path, format="JPEG", quality=92)
        rated_path.write_bytes(unrated_path.read_bytes())

        lrcat_path = tmp_path / "test_catalog.lrcat"
        _build_synthetic_lrcat(
            lrcat_path,
            root_folder=str(photos_dir),
            rel_folder="",
            entries=[
                {
                    "baseName": "IMG_1001 - Copy",
                    "extension": "JPG",
                    "rating": 4,
                    "pick": 1,
                    "colorLabels": "Green",
                    "edited": True,
                },
                {
                    "baseName": "IMG_1001",
                    "extension": "JPG",
                    "rating": 0,
                    "pick": 0,
                    "colorLabels": "",
                    "edited": False,
                },
            ],
        )

        size_before = lrcat_path.stat().st_size
        sha_before = hashlib.sha256(lrcat_path.read_bytes()).hexdigest()

        # 1. Connect read-only via POST /api/lightroom/catalog
        r_conn = client.post("/api/lightroom/catalog", json={"catalog_path": str(lrcat_path)})
        assert r_conn.status_code == 200
        conn_data = r_conn.json()
        assert conn_data["connected"] is True
        assert conn_data["indexed_count"] == 2
        assert conn_data["photo_count"] == 2
        assert conn_data["rated_count"] == 1
        assert conn_data["edited_count"] == 1

        # Verify .lrcat file was NOT modified (read-only guarantee)
        assert lrcat_path.stat().st_size == size_before
        assert hashlib.sha256(lrcat_path.read_bytes()).hexdigest() == sha_before

        # 2. Scan folder and verify LR metadata + prioritization in GET /api/results
        r_scan = client.post(
            "/api/scan/start",
            json={"folders": [str(photos_dir)], "mode": "exact", "exact_algo": "xxHash"},
        )
        assert r_scan.status_code == 200
        _wait_for_scan_done(client)

        res = client.get("/api/results", params={"all": "true"}).json()
        assert res["total_sets"] == 1
        by_name = {m["name"]: m for m in res["sets"][0]["metas"]}

        rated_meta = by_name["IMG_1001 - Copy.JPG"]
        unrated_meta = by_name["IMG_1001.JPG"]

        assert rated_meta["lr_in_catalog"] is True
        assert rated_meta["lr_rating"] == 4
        assert rated_meta["lr_pick"] == 1
        assert rated_meta["lr_edited"] is True
        assert rated_meta["is_best"] is True

        assert unrated_meta["lr_in_catalog"] is True
        assert unrated_meta["lr_rating"] == 0
        assert unrated_meta["lr_pick"] == 0
        assert unrated_meta["lr_edited"] is False
        assert unrated_meta["is_best"] is False

        # 3. Export rejects into isolated LIGHTROOM_REJECTS_FILE
        r_exp = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [str(unrated_path)]},
        )
        assert r_exp.status_code == 200
        exp_data = r_exp.json()
        assert exp_data["ok"] is True
        assert exp_data["exported"] == 1
        rejects_file = paths["lightroom_rejects_file"]
        assert rejects_file.is_file()
        exported_json = json.loads(rejects_file.read_text(encoding="utf-8"))
        assert exported_json["version"] == APP_VERSION
        assert exported_json["count"] == 1
        assert os.path.normpath(str(unrated_path)) in exported_json["paths"]

        # 4. Disconnect catalog via DELETE /api/lightroom/catalog
        r_disc = client.delete("/api/lightroom/catalog")
        assert r_disc.status_code == 200
        assert r_disc.json()["connected"] is False

        # 5. Verify Lightroom Lua plugin files exist in repository
        plugin_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "lightroom_plugin",
            "DupFinderPro.lrplugin",
        )
        assert os.path.isfile(os.path.join(plugin_dir, "Info.lua"))
        assert os.path.isfile(os.path.join(plugin_dir, "ImportRejects.lua"))


class TestWebApiV801Features:
    def test_lightroom_collections_virtual_copy_detect_and_pending_rejects(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image
        from backend.lightroom_bridge import detect_lightroom_catalogs

        client, _ = isolated_api_client
        photos_dir = tmp_path / "lr_pro_photos"
        photos_dir.mkdir()

        plain_path = photos_dir / "IMG_2001.JPG"
        coll_path = photos_dir / "IMG_2001 - Copy.JPG"
        Image.new("RGB", (96, 96), (60, 140, 200)).save(plain_path, format="JPEG", quality=92)
        coll_path.write_bytes(plain_path.read_bytes())

        lrcat_path = tmp_path / "ProCatalog.lrcat"
        _build_synthetic_lrcat(
            lrcat_path,
            root_folder=str(photos_dir),
            rel_folder="",
            entries=[
                {
                    "baseName": "IMG_2001 - Copy",
                    "extension": "JPG",
                    "rating": 0,
                    "pick": 0,
                    "colorLabels": "",
                    "edited": False,
                    "copyName": "Copy 1",
                    "collections": 2,
                },
                {
                    "baseName": "IMG_2001",
                    "extension": "JPG",
                    "rating": 0,
                    "pick": 0,
                    "colorLabels": "",
                    "edited": False,
                    "copyName": "",
                    "collections": 0,
                },
            ],
        )

        # 1. Connect synthetic catalog and scan -> collections & virtual copy win is_best
        r_conn = client.post("/api/lightroom/catalog", json={"catalog_path": str(lrcat_path)})
        assert r_conn.status_code == 200
        assert r_conn.json()["connected"] is True

        r_scan = client.post(
            "/api/scan/start",
            json={"folders": [str(photos_dir)], "mode": "exact", "exact_algo": "xxHash"},
        )
        assert r_scan.status_code == 200
        _wait_for_scan_done(client)

        res = client.get("/api/results", params={"all": "true"}).json()
        assert res["total_sets"] == 1
        by_name = {m["name"]: m for m in res["sets"][0]["metas"]}
        coll_meta = by_name["IMG_2001 - Copy.JPG"]
        plain_meta = by_name["IMG_2001.JPG"]

        assert coll_meta["lr_collections"] == 2
        assert coll_meta["lr_virtual_copy"] is True
        assert coll_meta["is_best"] is True
        assert plain_meta["lr_collections"] == 0
        assert plain_meta["lr_virtual_copy"] is False
        assert plain_meta["is_best"] is False

        # 2. detect_lightroom_catalogs ignores Backups/, Helper & Previews catalogs
        detect_root = tmp_path / "lr_detect_root"
        backups_dir = detect_root / "Backups"
        detect_root.mkdir()
        backups_dir.mkdir()
        main_cat = detect_root / "MainCatalog.lrcat"
        backup_cat = backups_dir / "old.lrcat"
        helper_cat = detect_root / "Catalog Helper.lrcat"
        previews_cat = detect_root / "Catalog Previews.lrcat"
        for f in (main_cat, backup_cat, helper_cat, previews_cat):
            f.write_bytes(b"SQLite format 3\x00")

        detected = detect_lightroom_catalogs([str(detect_root)])
        detected_paths = {os.path.normcase(os.path.normpath(d["path"])) for d in detected}
        assert os.path.normcase(os.path.normpath(str(main_cat))) in detected_paths
        assert os.path.normcase(os.path.normpath(str(backup_cat))) not in detected_paths
        assert os.path.normcase(os.path.normpath(str(helper_cat))) not in detected_paths
        assert os.path.normcase(os.path.normpath(str(previews_cat))) not in detected_paths

        # 3. GET /api/lightroom/detect & GET /api/lightroom/status pending_rejects
        r_det = client.get("/api/lightroom/detect")
        assert r_det.status_code == 200
        det_payload = r_det.json()
        assert "catalogs" in det_payload and isinstance(det_payload["catalogs"], list)

        r_status_0 = client.get("/api/lightroom/status")
        assert r_status_0.status_code == 200
        assert r_status_0.json()["pending_rejects"] == 0

        r_exp = client.post(
            "/api/lightroom/export-rejects",
            json={"paths": [str(plain_path)]},
        )
        assert r_exp.status_code == 200
        assert r_exp.json()["exported"] == 1

        r_status_1 = client.get("/api/lightroom/status")
        assert r_status_1.status_code == 200
        assert r_status_1.json()["pending_rejects"] == 1

    def test_center_weighted_sharpness_prefers_sharp_center(self, tmp_path):
        import numpy as np
        from PIL import Image
        from backend.quality_utils import compute_image_quality

        yy, xx = np.indices((128, 128))
        checker = (((xx // 2) + (yy // 2)) % 2) * 255
        center_mask = (xx >= 32) & (xx < 96) & (yy >= 32) & (yy < 96)

        # Image A: sharp checkerboard in center, smooth gray border
        arr_a = np.full((128, 128), 128, dtype=np.uint8)
        arr_a[center_mask] = checker[center_mask].astype(np.uint8)

        # Image B: smooth gray center, sharp checkerboard only on border
        arr_b = np.full((128, 128), 128, dtype=np.uint8)
        arr_b[~center_mask] = checker[~center_mask].astype(np.uint8)

        img_a_path = tmp_path / "center_sharp.png"
        img_b_path = tmp_path / "border_sharp.png"
        Image.fromarray(arr_a, mode="L").convert("RGB").save(img_a_path, format="PNG")
        Image.fromarray(arr_b, mode="L").convert("RGB").save(img_b_path, format="PNG")

        q_a = compute_image_quality(str(img_a_path))
        q_b = compute_image_quality(str(img_b_path))
        assert q_a["sharpness"] > q_b["sharpness"]

    def test_fix_exif_date_action_and_undo_redo_labels(self, isolated_api_client, tmp_path):
        from datetime import datetime
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "exif_fix_dir"
        scan_dir.mkdir()

        with_exif = scan_dir / "with_exif.jpg"
        without_exif = scan_dir / "without_exif.jpg"

        img = Image.new("RGB", (64, 64), (100, 150, 200))
        exif = Image.Exif()
        exif[0x9003] = "2019:04:20 13:13:00"
        img.save(with_exif, format="JPEG", exif=exif)
        Image.new("RGB", (64, 64), (120, 120, 120)).save(without_exif, format="JPEG")

        # Set a known recent mtime so the change to 2019 is unambiguous
        orig_ts = datetime(2025, 6, 15, 10, 0, 0).timestamp()
        os.utime(with_exif, (orig_ts, orig_ts))
        orig_mtime_before = os.path.getmtime(with_exif)

        client.app.state.ctx.folders = [str(scan_dir)]

        r_fix = client.post(
            "/api/actions/fix-exif-date",
            json={"paths": [str(with_exif), str(without_exif)]},
        )
        assert r_fix.status_code == 200
        fix_data = r_fix.json()
        assert fix_data["ok"] is True
        assert fix_data["updated"] == 1
        assert fix_data["skipped"] == 1
        assert fix_data["can_undo"] is True
        assert isinstance(fix_data.get("undo_label"), str) and len(fix_data["undo_label"].strip()) > 0

        new_mtime = os.path.getmtime(with_exif)
        assert datetime.fromtimestamp(new_mtime).year == 2019

        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        undo_data = r_undo.json()
        assert undo_data["ok"] is True
        assert undo_data["can_redo"] is True
        assert isinstance(undo_data.get("redo_label"), str) and len(undo_data["redo_label"].strip()) > 0
        assert os.path.getmtime(with_exif) == pytest.approx(orig_mtime_before, abs=1.0)

    def test_german_compound_keyword_translation(self):
        from backend.text_search import translate_query_de_to_en

        translated, was_translated = translate_query_de_to_en(
            "Sandstrand, Geburtstagskuchen, Berggipfel, Hundespielzeug"
        )
        assert was_translated is True
        low = translated.lower()
        for expected in ("beach", "birthday", "cake", "mountain", "dog"):
            assert expected in low

    def test_single_instance_reverse_image_handoff(self, tmp_path, monkeypatch):
        from PIL import Image

        vault_dir = tmp_path / "vault"
        vault_meta = vault_dir / "metadata.json"
        exports_dir = tmp_path / "exports"
        profiles_dir = tmp_path / "profiles"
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
        monkeypatch.setattr(server_mod, "EXPORTS_DIR", str(exports_dir))
        monkeypatch.setattr(server_mod, "PROFILES_DIR", str(profiles_dir))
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

        valid_img = tmp_path / "handoff_query.jpg"
        Image.new("RGB", (64, 64), (30, 170, 220)).save(valid_img, format="JPEG")

        app = create_app(instance_token="rev_handoff_token_801")
        with TestClient(app) as client:
            r_focus = client.post(
                "/api/instance/focus",
                json={
                    "token": "rev_handoff_token_801",
                    "folders": [],
                    "reverse_image": str(valid_img),
                },
            )
            assert r_focus.status_code == 200
            assert r_focus.json()["ok"] is True
            assert r_focus.json()["reverse_image"] == os.path.normpath(os.path.abspath(str(valid_img)))

            r_thumb = client.get("/api/thumbnail", params={"path": str(valid_img), "size": 64})
            assert r_thumb.status_code == 200
            assert r_thumb.headers["content-type"].startswith("image/jpeg")


class TestWebApiV810Foundation:
    def test_schemas_defaults_extra_ignore_and_server_reexports(self):
        import web_api.schemas as schemas_mod
        from web_api.schemas import (
            AppSettings,
            DEFAULT_SETTINGS,
            SettingsPatchRequest,
            build_default_settings,
        )

        # Single source of truth: AppSettings defaults match DEFAULT_SETTINGS
        assert AppSettings().model_dump() == DEFAULT_SETTINGS
        built = build_default_settings(active_ai_model="dinov2-small-int8.onnx")
        assert built["active_ai_model"] == "dinov2-small-int8.onnx"
        assert DEFAULT_SETTINGS["active_ai_model"] is None

        # Unknown keys are silently ignored (forward compatibility)
        parsed_settings = AppSettings(theme="light", unknown_future_key="ignored_val")
        assert parsed_settings.theme == "light"
        assert not hasattr(parsed_settings, "unknown_future_key")

        assert SettingsPatchRequest.model_config.get("extra") == "ignore"
        patch_req = SettingsPatchRequest(theme="light", unknown_future_key=12345)
        assert patch_req.theme == "light"
        assert not hasattr(patch_req, "unknown_future_key")

        # Backward-compatible re-exports on web_api.server
        for symbol in schemas_mod.__all__:
            assert hasattr(server_mod, symbol), f"web_api.server missing re-export: {symbol}"
            assert getattr(server_mod, symbol) is getattr(schemas_mod, symbol)

    def test_ranking_choose_best_index_priorities(self):
        from web_api.ranking import choose_best_index

        assert choose_best_index([], "similar") == 0

        # 1. Protected folder overrides Lightroom Pick, quality, resolution, size
        metas_protected = [
            {
                "name": "pick.jpg",
                "is_protected": False,
                "lr_pick": 1,
                "lr_rating": 5,
                "quality_score": 99.0,
                "resolution": (4000, 3000),
                "size": 5_000_000,
                "mtime": 100.0,
            },
            {
                "name": "archive.jpg",
                "is_protected": True,
                "lr_pick": 0,
                "lr_rating": 0,
                "quality_score": 10.0,
                "resolution": (800, 600),
                "size": 100_000,
                "mtime": 200.0,
            },
        ]
        assert choose_best_index(metas_protected, "similar") == 1

        # 2. Lightroom Pick > Rating > Edited > Collections > Virtual Copy > Not Rejected
        metas_lr = [
            {"name": "plain.jpg", "lr_pick": 0, "lr_rating": 0, "quality_score": 95.0},
            {"name": "rejected.jpg", "lr_pick": -1, "lr_rating": 0, "quality_score": 99.0},
            {"name": "vc.jpg", "lr_pick": 0, "lr_virtual_copy": True, "quality_score": 50.0},
            {"name": "coll.jpg", "lr_pick": 0, "lr_collections": 2, "quality_score": 40.0},
            {"name": "rated.jpg", "lr_pick": 0, "lr_rating": 4, "quality_score": 30.0},
            {"name": "picked.jpg", "lr_pick": 1, "lr_rating": 1, "quality_score": 20.0},
        ]
        assert choose_best_index(metas_lr, "similar") == 5  # picked
        assert choose_best_index(metas_lr[:5], "similar") == 4  # rated
        assert choose_best_index(metas_lr[:4], "similar") == 3  # collections
        assert choose_best_index(metas_lr[:3], "similar") == 2  # virtual copy
        assert choose_best_index(metas_lr[:2], "similar") == 0  # plain beats rejected

        # 3. Quality score overrides larger size when protection & LR metadata match
        metas_quality = [
            {"name": "a.jpg", "quality_score": 45.0, "resolution": (2000, 2000), "size": 3_000_000},
            {"name": "b.jpg", "quality_score": 88.5, "resolution": (1000, 1000), "size": 500_000},
        ]
        assert choose_best_index(metas_quality, "similar") == 1

        # 4. Clean original filename beats copy-like filename ("- Copy") on tie
        metas_clean_name = [
            {
                "name": "IMG_1001 - Copy.jpg",
                "quality_score": 80.0,
                "resolution": (1920, 1080),
                "size": 1_000_000,
                "mtime": 100.0,
            },
            {
                "name": "IMG_1001.jpg",
                "quality_score": 80.0,
                "resolution": (1920, 1080),
                "size": 1_000_000,
                "mtime": 200.0,
            },
        ]
        assert choose_best_index(metas_clean_name, "exact") == 1

        # 5. Reverse mode prefers is_query, audio mode prefers protected > lossless > clean name
        assert choose_best_index([{"name": "a.jpg"}, {"name": "q.jpg", "is_query": True}], "reverse") == 1
        metas_audio = [
            {"name": "track - Copy.flac", "lossless": True, "bitrate": 1000, "sample_rate": 44100, "size": 1000},
            {"name": "track.flac", "lossless": True, "bitrate": 1000, "sample_rate": 44100, "size": 1000},
        ]
        assert choose_best_index(metas_audio, "audio") == 1

    def test_ranking_flag_blurry_metas(self):
        from web_api.ranking import flag_blurry_metas

        assert flag_blurry_metas([], 0) == []

        # Reference sharpness >= 50: non-best items with 0 < sharpness < 40% are flagged
        metas_sharp_ref = [
            {"name": "best.jpg", "sharpness": 100.0},
            {"name": "blurry.jpg", "sharpness": 39.9},
            {"name": "borderline.jpg", "sharpness": 40.0},
            {"name": "sharp2.jpg", "sharpness": 85.0},
            {"name": "unknown.jpg", "sharpness": 0.0},
        ]
        assert flag_blurry_metas(metas_sharp_ref, best_idx=0) == [False, True, False, False, False]

        # Best item is never flagged even if another item is sharper
        metas_best_soft = [
            {"name": "best_protected.jpg", "sharpness": 60.0},
            {"name": "much_softer.jpg", "sharpness": 20.0},
        ]
        assert flag_blurry_metas(metas_best_soft, best_idx=0) == [False, True]

        # Reference sharpness < 50: nothing is flagged blurry
        metas_low_ref = [
            {"name": "soft_best.jpg", "sharpness": 49.0},
            {"name": "very_soft.jpg", "sharpness": 5.0},
        ]
        assert flag_blurry_metas(metas_low_ref, best_idx=0) == [False, False]

    def test_launcher_logging_shim_version_and_config_hygiene(self, tmp_path, monkeypatch):
        import logging
        import logging.handlers

        import build_exe
        import main as main_mod
        import main_v7 as main_v7_mod

        # 1. main._configure_logging uses RotatingFileHandler isolated to tmp_path
        isolated_log = tmp_path / "logs" / "scan_errors.log"
        monkeypatch.setattr(main_mod, "LOG_FILE", str(isolated_log))
        captured: dict = {}

        def _fake_basic_config(**kwargs):
            captured.update(kwargs)

        monkeypatch.setattr(logging, "basicConfig", _fake_basic_config)
        try:
            main_mod._configure_logging()
            handlers = captured.get("handlers") or []
            assert len(handlers) == 1
            handler = handlers[0]
            assert isinstance(handler, logging.handlers.RotatingFileHandler)
            assert os.path.normcase(os.path.abspath(handler.baseFilename)) == os.path.normcase(
                os.path.abspath(str(isolated_log))
            )
            assert handler.maxBytes > 0
            assert handler.backupCount >= 1
        finally:
            for h in captured.get("handlers") or []:
                h.close()

        # 2. main_v7 shim cleanly re-exports main & helpers
        assert main_v7_mod.main is main_mod.main
        assert main_v7_mod.create_app is main_mod.create_app
        assert main_v7_mod.APP_VERSION == APP_VERSION

        # 3. Unified version across build_exe and config
        assert build_exe.APP_VERSION == config_mod.APP_VERSION == APP_VERSION

        # 4. Legacy Tkinter constants removed from config.py
        assert not hasattr(config_mod, "RENDER_DELAY_MS")
        assert not hasattr(config_mod, "MAX_WIDGET_BATCH_SIZE")


class TestWebApiV811Features:
    def test_generic_sidecar_sync_discovery_rename_undo_and_settings(
        self, isolated_api_client, tmp_path
    ):
        from backend.commands import RenameFileCommand, find_sidecar_files

        client, _ = isolated_api_client
        shoot_dir = tmp_path / "sidecar_shoot"
        shoot_dir.mkdir()

        raw_file = shoot_dir / "IMG_1234.CR3"
        sc_xmp = shoot_dir / "IMG_1234.CR3.xmp"
        sc_dop = shoot_dir / "IMG_1234.CR3.dop"
        sc_pp3 = shoot_dir / "IMG_1234.CR3.pp3"
        sc_cos = shoot_dir / "IMG_1234.cos"

        raw_file.write_bytes(b"RAWDATA")
        sc_xmp.write_text("<x:xmpmeta/>", encoding="utf-8")
        sc_dop.write_text("Sidecar = {}", encoding="utf-8")
        sc_pp3.write_text("[Version]\nAppVersion=5.10\n", encoding="utf-8")
        sc_cos.write_text("<E/>", encoding="utf-8")

        # 1. find_sidecar_files discovers all 4 sidecars simultaneously
        found = find_sidecar_files(str(raw_file))
        found_names = {os.path.basename(p) for p in found}
        assert found_names == {
            "IMG_1234.CR3.xmp",
            "IMG_1234.CR3.dop",
            "IMG_1234.CR3.pp3",
            "IMG_1234.cos",
        }

        # 2. RenameFileCommand with sync_xmp=True and sidecar_extensions=[".xmp", ".dop"]
        cmd = RenameFileCommand(
            app_state=None,
            old_path=str(raw_file),
            new_name="PORTRAIT_0001.CR3",
            sync_xmp=True,
            sidecar_extensions=[".xmp", ".dop"],
        )
        assert cmd.execute() is True

        renamed_raw = shoot_dir / "PORTRAIT_0001.CR3"
        renamed_xmp = shoot_dir / "PORTRAIT_0001.CR3.xmp"
        renamed_dop = shoot_dir / "PORTRAIT_0001.CR3.dop"
        assert renamed_raw.is_file()
        assert renamed_xmp.is_file()
        assert renamed_dop.is_file()
        assert not raw_file.exists()
        assert not sc_xmp.exists()
        assert not sc_dop.exists()
        # Non-configured sidecars remain untouched
        assert sc_pp3.is_file()
        assert sc_cos.is_file()

        # Undo restores both sidecars and raw file exactly
        assert cmd.undo() is True
        assert raw_file.is_file()
        assert sc_xmp.is_file()
        assert sc_dop.is_file()
        assert not renamed_raw.exists()
        assert not renamed_xmp.exists()
        assert not renamed_dop.exists()

        # 3. PATCH /api/settings normalizes sidecar_extensions and rejects invalid values
        r_ok = client.patch(
            "/api/settings",
            json={"sidecar_extensions": ["xmp", ".DOP", ".pp3"]},
        )
        assert r_ok.status_code == 200
        assert r_ok.json()["sidecar_extensions"] == [".xmp", ".dop", ".pp3"]

        r_bad_trav = client.patch(
            "/api/settings",
            json={"sidecar_extensions": ["../bad"]},
        )
        assert r_bad_trav.status_code == 400

        r_too_many = client.patch(
            "/api/settings",
            json={"sidecar_extensions": [f".ext{i}" for i in range(13)]},
        )
        assert r_too_many.status_code == 400

    def test_video_creation_time_and_fix_exif_date_command_undo(self, tmp_path):
        from datetime import datetime, timezone

        import av
        import numpy as np

        from backend.commands import FixExifDateCommand
        from backend.video_utils import extract_video_creation_timestamp

        mp4_path = tmp_path / "clip_2020.mp4"
        with av.open(str(mp4_path), "w") as container:
            container.metadata["creation_time"] = "2020-08-15T14:30:00Z"
            stream = container.add_stream("mpeg4", rate=1)
            cctx = getattr(stream, "cctx", None) or getattr(stream, "codec_context", stream)
            cctx.width = 64
            cctx.height = 64
            cctx.pix_fmt = "yuv420p"
            img = np.full((64, 64, 3), 128, dtype=np.uint8)
            frame = av.VideoFrame.from_ndarray(img, format="rgb24")
            for packet in stream.encode(frame):
                container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)

        ts = extract_video_creation_timestamp(str(mp4_path))
        assert ts is not None
        assert datetime.fromtimestamp(ts, tz=timezone.utc).year == 2020

        # Set a known different mtime before running FixExifDateCommand
        orig_ts = 1_700_000_000.0
        os.utime(mp4_path, (orig_ts, orig_ts))
        orig_mtime_ns = os.stat(mp4_path).st_mtime_ns

        cmd = FixExifDateCommand([str(mp4_path)])
        assert cmd.execute() is True
        assert cmd.updated_count == 1
        updated_mtime = os.stat(mp4_path).st_mtime
        assert datetime.fromtimestamp(updated_mtime, tz=timezone.utc).year == 2020

        assert cmd.undo() is True
        assert os.stat(mp4_path).st_mtime_ns == orig_mtime_ns

    def test_windows_robustness_long_path_and_monitor_bounds(self):
        import main as main_mod
        from utils.helpers import win_long_path

        # Short path stays unchanged
        short_path = r"C:\Photos\img.jpg"
        assert win_long_path(short_path) == short_path

        # Long local path (>= 248 chars) gets \\?\ prefix on Windows, without double-prefix
        long_local = "C:\\" + ("a" * 60 + "\\") * 4 + "photo_very_long_name.jpg"
        assert len(long_local) >= 248
        prefixed_local = win_long_path(long_local)
        if os.name == "nt":
            assert prefixed_local.startswith("\\\\?\\")
            assert not prefixed_local.startswith("\\\\?\\\\\\?\\")
            assert win_long_path(prefixed_local) == prefixed_local
        else:
            assert prefixed_local == long_local

        # Long UNC path gets \\?\UNC\ prefix on Windows, without double-prefix
        long_unc = "\\\\server\\share\\" + ("b" * 60 + "\\") * 4 + "photo_unc_long.jpg"
        assert len(long_unc) >= 248
        prefixed_unc = win_long_path(long_unc)
        if os.name == "nt":
            assert prefixed_unc.startswith("\\\\?\\UNC\\")
            assert not prefixed_unc.startswith("\\\\?\\UNC\\\\\\?\\")
            assert win_long_path(prefixed_unc) == prefixed_unc
        else:
            assert prefixed_unc == long_unc

        # Off-screen rectangle is not on any active monitor on Windows
        if os.name == "nt":
            assert main_mod._is_rect_on_active_monitor(999999, 999999, 800, 600) is False

    def test_hash_cache_corrupt_db_recovery_and_compact_endpoint(
        self, isolated_api_client, isolated_hash_cache, tmp_path
    ):
        from backend.hashing_utils import HashCache

        # 1. Corrupt DB file is quarantined to *.corrupt.* and replaced with a working DB
        corrupt_dir = tmp_path / "corrupt_cache_test"
        corrupt_dir.mkdir()
        corrupt_db = corrupt_dir / "hash_cache.db"
        corrupt_db.write_bytes(b"not a valid sqlite db")

        cache = HashCache(str(corrupt_db))
        try:
            assert cache.enabled is True
            quarantined = list(corrupt_dir.glob("hash_cache.db.corrupt.*"))
            assert len(quarantined) == 1
            assert quarantined[0].read_bytes() == b"not a valid sqlite db"

            cache.set("C:\\dummy\\file.bin", 123, 456789, "full:xxHash", "deadbeef")
            assert cache.get("C:\\dummy\\file.bin", 123, 456789, "full:xxHash") == "deadbeef"
        finally:
            cache.close()

        # 2. POST /api/cache/compact returns 200 with expected stats & integrity="ok"
        client, _ = isolated_api_client
        sample = tmp_path / "compact_sample.bin"
        sample.write_bytes(b"compact-test-data")
        st = os.stat(sample)
        isolated_hash_cache.set(
            str(sample), st.st_size, st.st_mtime_ns, "full:xxHash", "abc123"
        )

        r_compact = client.post("/api/cache/compact")
        assert r_compact.status_code == 200
        cdata = r_compact.json()
        assert cdata["ok"] is True
        assert cdata["integrity"] == "ok"
        assert isinstance(cdata["size_before_bytes"], int)
        assert isinstance(cdata["size_after_bytes"], int)
        assert isinstance(cdata["freed_bytes"], int)
        assert cdata["entries"] == 1


def _build_synthetic_darktable_db(db_path, folder: str, rows: list[dict]) -> None:
    """Creates a synthetic darktable library.db SQLite catalog for read-only tests."""
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        cur.executescript(
            """
            CREATE TABLE film_rolls (
                id INTEGER PRIMARY KEY,
                folder TEXT NOT NULL
            );
            CREATE TABLE images (
                id INTEGER PRIMARY KEY,
                film_id INTEGER NOT NULL,
                filename TEXT NOT NULL,
                flags INTEGER DEFAULT 0,
                version INTEGER DEFAULT 0
            );
            CREATE TABLE history (
                imgid INTEGER NOT NULL,
                num INTEGER DEFAULT 0,
                operation TEXT NOT NULL,
                enabled INTEGER DEFAULT 1
            );
            CREATE TABLE color_labels (
                imgid INTEGER NOT NULL,
                color INTEGER NOT NULL
            );
            CREATE TABLE tags (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE tagged_images (
                imgid INTEGER NOT NULL,
                tagid INTEGER NOT NULL
            );
            """
        )
        cur.execute("INSERT INTO film_rolls (id, folder) VALUES (1, ?)", (folder,))
        tag_name_to_id: dict[str, int] = {}
        next_tag_id = 1
        for row in rows:
            img_id = row["id"]
            cur.execute(
                "INSERT INTO images (id, film_id, filename, flags, version) VALUES (?, 1, ?, ?, ?)",
                (img_id, row["filename"], row.get("flags", 0), row.get("version", 0)),
            )
            for idx, hist_entry in enumerate(row.get("history", [])):
                op, enabled = hist_entry
                cur.execute(
                    "INSERT INTO history (imgid, num, operation, enabled) VALUES (?, ?, ?, ?)",
                    (img_id, idx, op, enabled),
                )
            for color_id in row.get("colors", []):
                cur.execute(
                    "INSERT INTO color_labels (imgid, color) VALUES (?, ?)",
                    (img_id, color_id),
                )
            for tag_name in row.get("tags", []):
                tid = tag_name_to_id.get(tag_name)
                if tid is None:
                    tid = next_tag_id
                    next_tag_id += 1
                    tag_name_to_id[tag_name] = tid
                    cur.execute("INSERT INTO tags (id, name) VALUES (?, ?)", (tid, tag_name))
                cur.execute(
                    "INSERT INTO tagged_images (imgid, tagid) VALUES (?, ?)",
                    (img_id, tid),
                )
        conn.commit()
    finally:
        conn.close()


class TestWebApiV820UniversalCatalogBridge:
    def test_darktable_flags_history_filter_multiversion_and_readonly_sha256(
        self, tmp_path
    ):
        from backend.catalog_bridge import DarktableCatalogAdapter

        photos_dir = tmp_path / "dt_photos"
        photos_dir.mkdir()
        db_path = tmp_path / "library.db"

        _build_synthetic_darktable_db(
            db_path,
            str(photos_dir),
            [
                # Foto A: version=0, flags=4, real history module exposure (enabled=1),
                # color_labels green (2), user tag Urlaub + internal darktable|changed
                {
                    "id": 1,
                    "filename": "photo_a.cr3",
                    "flags": 4,
                    "version": 0,
                    "history": [("rawprepare", 1), ("exposure", 1)],
                    "colors": [2],
                    "tags": ["Urlaub", "darktable|changed"],
                },
                # Foto B: legacy < 3.6 rejected (flags=6)
                {
                    "id": 2,
                    "filename": "photo_b.cr3",
                    "flags": 6,
                    "version": 0,
                },
                # Foto C: modern >= 3.6 rejected with 3 stars (flags = 8 | 3 = 11)
                {
                    "id": 3,
                    "filename": "photo_c.cr3",
                    "flags": 8 | 3,
                    "version": 0,
                },
                # Foto D: virtual duplicate (version=0 rejected flags=8, version=1 5-star flags=5)
                {
                    "id": 4,
                    "filename": "photo_d.cr3",
                    "flags": 8,
                    "version": 0,
                },
                {
                    "id": 5,
                    "filename": "photo_d.cr3",
                    "flags": 5,
                    "version": 1,
                },
                # Foto E: unedited RAW with ONLY base modules in history
                {
                    "id": 6,
                    "filename": "photo_e.cr3",
                    "flags": 0,
                    "version": 0,
                    "history": [("rawprepare", 1), ("demosaic", 1), ("colorin", 1)],
                },
            ],
        )

        size_before = os.path.getsize(db_path)
        sha_before = hashlib.sha256(db_path.read_bytes()).hexdigest()

        adapter = DarktableCatalogAdapter()
        stats = adapter.load_catalog_readonly(str(db_path))
        assert stats["provider"] == "darktable"
        assert stats["indexed_count"] == 5

        # Foto A
        meta_a = adapter.lookup(str(photos_dir / "photo_a.cr3"))
        assert meta_a is not None
        assert meta_a.rating == 4
        assert meta_a.rejected is False
        assert meta_a.edited is True
        assert meta_a.label == "green"
        assert meta_a.collections == 1
        assert meta_a.source == "darktable"

        # Foto B (legacy < 3.6 rejected)
        meta_b = adapter.lookup(str(photos_dir / "photo_b.cr3"))
        assert meta_b is not None
        assert meta_b.rejected is True
        assert meta_b.rating == 0

        # Foto C (modern >= 3.6 rejected with 3 stars)
        meta_c = adapter.lookup(str(photos_dir / "photo_c.cr3"))
        assert meta_c is not None
        assert meta_c.rejected is True
        assert meta_c.rating == 3

        # Foto D (virtual duplicate aggregated)
        meta_d = adapter.lookup(str(photos_dir / "photo_d.cr3"))
        assert meta_d is not None
        assert meta_d.rating == 5
        assert meta_d.virtual_copy is True
        assert meta_d.rejected is False

        # Foto E (base modules only -> edited is False)
        meta_e = adapter.lookup(str(photos_dir / "photo_e.cr3"))
        assert meta_e is not None
        assert meta_e.edited is False

        # Strictly 100% Read-Only: size & SHA-256 unchanged
        assert os.path.getsize(db_path) == size_before
        assert hashlib.sha256(db_path.read_bytes()).hexdigest() == sha_before

    def test_generic_catalog_api_darktable_ranking_export_disconnect_and_lua_plugin(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, paths = isolated_api_client
        shoot_dir = tmp_path / "dt_api_shoot"
        shoot_dir.mkdir()

        # Two identical images: one rejected in darktable, one 4-star edited
        rejected_img = shoot_dir / "a_rejected.jpg"
        rated_img = shoot_dir / "z_edited_4star.jpg"
        Image.new("RGB", (64, 64), (40, 110, 190)).save(rejected_img, format="JPEG")
        rated_img.write_bytes(rejected_img.read_bytes())

        db_path = tmp_path / "library.db"
        _build_synthetic_darktable_db(
            db_path,
            str(shoot_dir),
            [
                {
                    "id": 1,
                    "filename": "a_rejected.jpg",
                    "flags": 8,  # rejected
                    "version": 0,
                },
                {
                    "id": 2,
                    "filename": "z_edited_4star.jpg",
                    "flags": 4,  # 4 stars
                    "version": 0,
                    "history": [("rawprepare", 1), ("exposure", 1)],
                },
            ],
        )

        # 1. Connect darktable catalog via generic POST /api/catalog/connect
        r_conn = client.post(
            "/api/catalog/connect",
            json={"provider": "darktable", "catalog_path": str(db_path)},
        )
        assert r_conn.status_code == 200
        conn_data = r_conn.json()
        assert conn_data["connected"] is True
        assert conn_data["provider"] == "darktable"
        assert conn_data["indexed_count"] == 2

        # 2. End-to-end exact scan -> darktable metadata & ranking applied
        r_scan = client.post(
            "/api/scan/start",
            json={"folders": [str(shoot_dir)], "mode": "exact"},
        )
        assert r_scan.status_code == 200
        _wait_for_scan_done(client)

        r_res = client.get("/api/results")
        assert r_res.status_code == 200
        res_data = r_res.json()
        assert res_data["total_sets"] == 1
        metas_by_name = {m["name"]: m for m in res_data["sets"][0]["metas"]}

        rej_meta = metas_by_name["a_rejected.jpg"]
        rated_meta = metas_by_name["z_edited_4star.jpg"]
        assert rej_meta["catalog_source"] == "darktable"
        assert rej_meta["catalog_rejected"] is True
        assert rej_meta["is_best"] is False
        assert rated_meta["catalog_source"] == "darktable"
        assert rated_meta["catalog_rejected"] is False
        assert rated_meta["is_best"] is True

        # 3. Export rejects into isolated DARKTABLE_REJECTS_FILE & verify pending_rejects
        r_exp = client.post(
            "/api/catalog/export-rejects",
            json={"provider": "darktable", "paths": [str(rejected_img)]},
        )
        assert r_exp.status_code == 200
        exp_data = r_exp.json()
        assert exp_data["ok"] is True
        assert exp_data["provider"] == "darktable"
        assert exp_data["exported"] == 1

        dt_rejects_file = paths["darktable_rejects_file"]
        assert dt_rejects_file.is_file()
        exported_json = json.loads(dt_rejects_file.read_text(encoding="utf-8"))
        assert exported_json["version"] == APP_VERSION
        assert exported_json["provider"] == "darktable"
        assert exported_json["count"] == 1
        assert os.path.normpath(str(rejected_img)) in exported_json["paths"]

        r_status = client.get("/api/catalog/status", params={"provider": "darktable"})
        assert r_status.status_code == 200
        assert r_status.json()["pending_rejects"] == 1

        # 4. Disconnect via DELETE /api/catalog/connect?provider=darktable
        r_disc = client.delete("/api/catalog/connect", params={"provider": "darktable"})
        assert r_disc.status_code == 200
        assert r_disc.json()["connected"] is False
        assert r_disc.json()["provider"] == "darktable"

        # 5. Verify darktable Lua plugin exists and sets img.rating = -1
        lua_plugin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "darktable_plugin",
            "dupfinder_bridge.lua",
        )
        assert os.path.isfile(lua_plugin)
        lua_text = open(lua_plugin, "r", encoding="utf-8").read()
        assert "img.rating = -1" in lua_text

    def test_darktable_numbered_duplicate_sidecars_discovery_and_rename_undo(
        self, tmp_path
    ):
        from backend.commands import RenameFileCommand, find_sidecar_files

        shoot_dir = tmp_path / "dt_sidecars"
        shoot_dir.mkdir()

        raw_file = shoot_dir / "IMG_1234.CR3"
        sc_base = shoot_dir / "IMG_1234.CR3.xmp"
        sc_dup1 = shoot_dir / "IMG_1234_01.CR3.xmp"
        sc_dup2 = shoot_dir / "IMG_1234_02.CR3.xmp"
        unrelated = shoot_dir / "IMG_1234_Strand.CR3.xmp"

        raw_file.write_bytes(b"RAWBYTES")
        sc_base.write_text("<x:xmpmeta id='0'/>", encoding="utf-8")
        sc_dup1.write_text("<x:xmpmeta id='1'/>", encoding="utf-8")
        sc_dup2.write_text("<x:xmpmeta id='2'/>", encoding="utf-8")
        unrelated.write_text("<x:xmpmeta id='strand'/>", encoding="utf-8")

        # 1. find_sidecar_files finds ONLY the 3 real sidecars and ignores IMG_1234_Strand.CR3.xmp
        found = find_sidecar_files(str(raw_file))
        found_names = {os.path.basename(p) for p in found}
        assert found_names == {
            "IMG_1234.CR3.xmp",
            "IMG_1234_01.CR3.xmp",
            "IMG_1234_02.CR3.xmp",
        }
        assert "IMG_1234_Strand.CR3.xmp" not in found_names

        # 2. RenameFileCommand(sync_xmp=True) renames numbered sidecars & undo restores them
        cmd = RenameFileCommand(
            app_state=None,
            old_path=str(raw_file),
            new_name="RENAMED.CR3",
            sync_xmp=True,
        )
        assert cmd.execute() is True

        assert (shoot_dir / "RENAMED.CR3").is_file()
        assert (shoot_dir / "RENAMED.CR3.xmp").is_file()
        assert (shoot_dir / "RENAMED_01.CR3.xmp").is_file()
        assert (shoot_dir / "RENAMED_02.CR3.xmp").is_file()
        assert not sc_dup1.exists()
        assert not sc_dup2.exists()
        # Unrelated file untouched
        assert unrelated.is_file()

        assert cmd.undo() is True
        assert raw_file.is_file()
        assert sc_base.is_file()
        assert sc_dup1.is_file()
        assert sc_dup2.is_file()
        assert not (shoot_dir / "RENAMED_01.CR3.xmp").exists()
        assert not (shoot_dir / "RENAMED_02.CR3.xmp").exists()
        assert unrelated.is_file()


class TestWebApiV830Features:
    def test_lightroom_published_services_protection_and_ranking(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image
        from web_api.ranking import choose_best_index

        client, _ = isolated_api_client
        shoot_dir = tmp_path / "lr_published_shoot"
        shoot_dir.mkdir()

        pub_img = shoot_dir / "a_published_0star.jpg"
        unpub_5star = shoot_dir / "b_unpublished_5star.jpg"
        Image.new("RGB", (64, 64), (70, 140, 210)).save(pub_img, format="JPEG")
        unpub_5star.write_bytes(pub_img.read_bytes())

        lrcat_path = tmp_path / "published_catalog.lrcat"
        _build_synthetic_lrcat(
            lrcat_path,
            str(shoot_dir),
            "",
            [
                {
                    "baseName": "a_published_0star",
                    "extension": "jpg",
                    "rating": 0,
                    "pick": 0,
                    "edited": False,
                    "published": True,
                },
                {
                    "baseName": "b_unpublished_5star",
                    "extension": "jpg",
                    "rating": 5,
                    "pick": 1,
                    "edited": True,
                    "collections": 2,
                    "published": False,
                },
            ],
        )

        # 1. Connect read-only Lightroom catalog and verify published_count == 1
        r_conn = client.post(
            "/api/lightroom/catalog",
            json={"catalog_path": str(lrcat_path)},
        )
        assert r_conn.status_code == 200
        conn_data = r_conn.json()
        assert conn_data["connected"] is True
        assert conn_data["published_count"] == 1

        r_status = client.get("/api/lightroom/status")
        assert r_status.status_code == 200
        assert r_status.json()["published_count"] == 1

        # 2. Direct choose_best_index() check: published beats 5-star picked unpublished duplicate
        metas_unit = [
            {
                "path": str(unpub_5star),
                "name": "b_unpublished_5star.jpg",
                "size": 5000,
                "mtime": 1000.0,
                "lr_rating": 5,
                "lr_pick": 1,
                "lr_edited": True,
                "lr_published": False,
                "is_published": False,
            },
            {
                "path": str(pub_img),
                "name": "a_published_0star.jpg",
                "size": 5000,
                "mtime": 2000.0,
                "lr_rating": 0,
                "lr_pick": 0,
                "lr_edited": False,
                "lr_published": True,
                "is_published": True,
            },
        ]
        assert choose_best_index(metas_unit, "exact") == 1

        # 3. End-to-end exact scan verifies lr_published/is_published and best ranking in /api/results
        r_scan = client.post(
            "/api/scan/start",
            json={"folders": [str(shoot_dir)], "mode": "exact"},
        )
        assert r_scan.status_code == 200
        _wait_for_scan_done(client)

        r_res = client.get("/api/results")
        assert r_res.status_code == 200
        res_data = r_res.json()
        assert res_data["total_sets"] == 1
        metas_by_name = {m["name"]: m for m in res_data["sets"][0]["metas"]}

        pub_meta = metas_by_name["a_published_0star.jpg"]
        unpub_meta = metas_by_name["b_unpublished_5star.jpg"]
        assert pub_meta["lr_published"] is True
        assert pub_meta["is_published"] is True
        assert pub_meta["is_best"] is True
        assert unpub_meta["lr_published"] is False
        assert unpub_meta["is_published"] is False
        assert unpub_meta["is_best"] is False

    def test_bidirectional_catalog_export_actions_both_formats_and_providers(
        self, isolated_api_client, tmp_path
    ):
        from PIL import Image

        client, paths = isolated_api_client
        shoot_dir = tmp_path / "export_actions_shoot"
        shoot_dir.mkdir()

        best_img = shoot_dir / "best.jpg"
        dup1_img = shoot_dir / "dup1.jpg"
        dup2_img = shoot_dir / "dup2.jpg"
        Image.new("RGB", (64, 64), (100, 150, 200)).save(best_img, format="JPEG")
        dup1_img.write_bytes(best_img.read_bytes())
        dup2_img.write_bytes(best_img.read_bytes())

        assert (
            client.post(
                "/api/scan/start",
                json={"folders": [str(shoot_dir)], "mode": "exact"},
            ).status_code
            == 200
        )
        _wait_for_scan_done(client)

        actions_file = paths["catalog_actions_file"]
        lr_rejects_file = paths["lightroom_rejects_file"]
        dt_rejects_file = paths["darktable_rejects_file"]

        # 1. Frontend payload format with provider="lightroom"
        r_lr = client.post(
            "/api/catalog/export-actions",
            json={
                "provider": "lightroom",
                "pick_paths": [str(best_img)],
                "reject_paths": [str(dup1_img)],
                "groups": [
                    {
                        "name": "Review Set #1",
                        "best_path": str(best_img),
                        "paths": [str(dup1_img), str(dup2_img)],
                    }
                ],
                "tag": "Urlaub",
                "tag_paths": [str(best_img), str(dup2_img)],
                "include_picks": True,
                "include_rejects": True,
                "include_labels": True,
                "include_groups": True,
                "include_tags": True,
            },
        )
        assert r_lr.status_code == 200
        lr_resp = r_lr.json()
        assert lr_resp["ok"] is True
        assert lr_resp["provider"] == "lightroom"
        assert lr_resp["counts"] == {
            "picks": 1,
            "rejects": 1,
            "groups": 1,
            "tags": 1,
            "ratings": 0,
            "color_labels": 2,
        }
        assert lr_resp["picks"] == 1
        assert lr_resp["rejects"] == 1
        assert lr_resp["groups"] == 1
        assert lr_resp["tags"] == 1

        assert actions_file.is_file()
        lr_actions = json.loads(actions_file.read_text(encoding="utf-8"))
        assert lr_actions["schema_version"] == 2
        assert lr_actions["version"] == APP_VERSION
        assert lr_actions["provider"] == "lightroom"
        assert lr_actions["picks"] == [os.path.normpath(str(best_img))]
        assert lr_actions["rejects"] == [os.path.normpath(str(dup1_img))]
        assert lr_actions["labels"]["green"] == [os.path.normpath(str(best_img))]
        assert lr_actions["labels"]["red"] == [os.path.normpath(str(dup1_img))]
        assert len(lr_actions["groups"]) == 1
        assert lr_actions["groups"][0]["leader"] == os.path.normpath(str(best_img))
        assert lr_actions["groups"][0]["members"] == [
            os.path.normpath(str(dup1_img)),
            os.path.normpath(str(dup2_img)),
        ]
        assert lr_actions["groups"][0]["label"] == "Review Set #1"
        assert lr_actions["tags"] == [
            {
                "tag": "Urlaub",
                "paths": [os.path.normpath(str(best_img)), os.path.normpath(str(dup2_img))],
            }
        ]

        # Verify v1 Lightroom rejects sync
        assert lr_rejects_file.is_file()
        lr_v1 = json.loads(lr_rejects_file.read_text(encoding="utf-8"))
        assert lr_v1["version"] == APP_VERSION
        assert lr_v1["count"] == 1
        assert lr_v1["paths"] == [os.path.normpath(str(dup1_img))]

        # 2. Backend payload format with provider="darktable"
        r_dt = client.post(
            "/api/catalog/export-actions",
            json={
                "provider": "darktable",
                "pick_paths": [str(best_img)],
                "reject_paths": [str(dup1_img), str(dup2_img)],
                "groups": [
                    {
                        "leader": str(best_img),
                        "members": [str(dup1_img), str(dup2_img)],
                        "label": "Burst A",
                    }
                ],
                "tags": [
                    {"tag": "Strand", "paths": [str(best_img)]},
                    {"tag": "Duplikat", "paths": [str(dup1_img), str(dup2_img)]},
                ],
                "include_picks": True,
                "include_rejects": True,
                "include_labels": True,
                "include_groups": True,
                "include_tags": True,
            },
        )
        assert r_dt.status_code == 200
        dt_resp = r_dt.json()
        assert dt_resp["ok"] is True
        assert dt_resp["provider"] == "darktable"
        assert dt_resp["counts"] == {
            "picks": 1,
            "rejects": 2,
            "groups": 1,
            "tags": 2,
            "ratings": 0,
            "color_labels": 3,
        }
        assert dt_resp["picks"] == 1
        assert dt_resp["rejects"] == 2
        assert dt_resp["groups"] == 1
        assert dt_resp["tags"] == 2

        dt_actions = json.loads(actions_file.read_text(encoding="utf-8"))
        assert dt_actions["schema_version"] == 2
        assert dt_actions["version"] == APP_VERSION
        assert dt_actions["provider"] == "darktable"
        assert dt_actions["picks"] == [os.path.normpath(str(best_img))]
        assert dt_actions["rejects"] == [
            os.path.normpath(str(dup1_img)),
            os.path.normpath(str(dup2_img)),
        ]
        assert dt_actions["groups"][0]["leader"] == os.path.normpath(str(best_img))
        assert dt_actions["groups"][0]["label"] == "Burst A"
        assert len(dt_actions["tags"]) == 2

        # Verify v1 darktable rejects sync
        assert dt_rejects_file.is_file()
        dt_v1 = json.loads(dt_rejects_file.read_text(encoding="utf-8"))
        assert dt_v1["version"] == APP_VERSION
        assert dt_v1["provider"] == "darktable"
        assert dt_v1["count"] == 2
        assert dt_v1["paths"] == [
            os.path.normpath(str(dup1_img)),
            os.path.normpath(str(dup2_img)),
        ]

    def test_catalog_vs_disk_audit_endpoint(self, isolated_api_client, tmp_path):
        from PIL import Image

        client, _ = isolated_api_client
        scan_dir = tmp_path / "audit_scan_dir"
        foreign_dir = tmp_path / "offline_external_drive"
        scan_dir.mkdir()
        # Note: foreign_dir is intentionally NOT created (simulates disconnected drive / out-of-scope folder)

        tracked_img = scan_dir / "tracked.jpg"
        untracked_img = scan_dir / "untracked.jpg"
        ignored_xmp = scan_dir / "tracked.xmp"
        missing_in_scope = scan_dir / "missing_in_scope.jpg"
        missing_foreign = foreign_dir / "missing_outside.jpg"

        Image.new("RGB", (64, 64), (30, 90, 150)).save(tracked_img, format="JPEG")
        Image.new("RGB", (64, 64), (150, 90, 30)).save(untracked_img, format="JPEG")
        ignored_xmp.write_text("<x:xmpmeta/>", encoding="utf-8")

        lrcat_path = tmp_path / "audit_catalog.lrcat"
        _build_synthetic_lrcat(
            lrcat_path,
            str(scan_dir),
            "",
            [
                {
                    "baseName": "tracked",
                    "extension": "jpg",
                    "rating": 3,
                },
                {
                    "baseName": "missing_in_scope",
                    "extension": "jpg",
                    "rating": 4,
                },
                {
                    "baseName": "missing_outside",
                    "extension": "jpg",
                    "rating": 5,
                    "root_folder": str(foreign_dir),
                    "rel_folder": "",
                },
            ],
        )

        # Connect Lightroom catalog
        r_conn = client.post(
            "/api/catalog/connect",
            json={"provider": "lightroom", "catalog_path": str(lrcat_path)},
        )
        assert r_conn.status_code == 200
        assert r_conn.json()["indexed_count"] == 3

        # Set active scan folder scope to scan_dir
        client.app.state.ctx.folders = [str(scan_dir)]

        r_audit = client.get("/api/catalog/audit", params={"provider": "lightroom"})
        assert r_audit.status_code == 200
        audit = r_audit.json()
        assert audit["connected"] is True
        assert audit["provider"] == "lightroom"
        assert audit["untracked_count"] == 1
        assert audit["missing_count"] == 1
        assert audit["truncated"] is False

        untracked_paths = [os.path.normpath(item["path"]) for item in audit["untracked"]]
        missing_paths = [os.path.normpath(item["path"]) for item in audit["missing"]]

        assert untracked_paths == [os.path.normpath(str(untracked_img))]
        assert os.path.normpath(str(ignored_xmp)) not in untracked_paths
        assert missing_paths == [os.path.normpath(str(missing_in_scope))]
        assert os.path.normpath(str(missing_foreign)) not in missing_paths

    def test_lua_plugins_v2_schema_and_v1_fallback_smoke(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        lr_lua = os.path.join(
            repo_root,
            "lightroom_plugin",
            "DupFinderPro.lrplugin",
            "ImportRejects.lua",
        )
        dt_lua = os.path.join(
            repo_root,
            "darktable_plugin",
            "dupfinder_bridge.lua",
        )

        assert os.path.isfile(lr_lua)
        lr_text = open(lr_lua, "r", encoding="utf-8").read()
        assert "catalog_actions.json" in lr_text
        assert "lightroom_rejects.json" in lr_text
        for token in ("picks", "rejects", "groups", "tags"):
            assert token in lr_text

        assert os.path.isfile(dt_lua)
        dt_text = open(dt_lua, "r", encoding="utf-8").read()
        assert "catalog_actions.json" in dt_text
        assert "darktable_rejects.json" in dt_text
        for token in ("picks", "rejects", "groups", "tags"):
            assert token in dt_text


class TestWebApiV860CatalogProUpdate:
    def test_settings_patch_protect_derivative_copies_persists(self, isolated_api_client):
        client, paths = isolated_api_client

        r_patch = client.patch(
            "/api/settings",
            json={"protect_derivative_copies": True},
        )
        assert r_patch.status_code == 200
        data = r_patch.json()
        assert data["protect_derivative_copies"] is True

        # Verify persisted in settings.json and reflected by /api/bootstrap
        saved = json.loads(paths["settings_file"].read_text(encoding="utf-8"))
        assert saved["protect_derivative_copies"] is True

        r_boot = client.get("/api/bootstrap")
        assert r_boot.status_code == 200
        assert r_boot.json()["settings"]["protect_derivative_copies"] is True

    def test_lightroom_stack_leader_and_ranking_priority(self, tmp_path):
        from backend.catalog_bridge import LightroomCatalogAdapter
        from web_api.ranking import choose_best_index

        photos_dir = tmp_path / "lr_stack_photos"
        photos_dir.mkdir()
        lrcat_path = tmp_path / "stack_test.lrcat"

        _build_synthetic_lrcat(
            lrcat_path,
            str(photos_dir),
            "",
            [
                {"baseName": "shot_leader", "extension": "CR3", "rating": 3, "edited": False},
                {"baseName": "shot_member", "extension": "CR3", "rating": 3, "edited": True},
                {"baseName": "shot_single", "extension": "CR3", "rating": 3, "edited": True},
            ],
        )

        # Add AgLibraryFolderStackImage table:
        # img_id 201 (shot_leader) is position=1, img_id 202 (shot_member) is position=2 in stack 77
        # img_id 203 (shot_single) is alone in stack 88 (COUNT(*) == 1 -> NOT a multi-photo stack)
        conn = sqlite3.connect(str(lrcat_path))
        try:
            cur = conn.cursor()
            cur.execute(
                "CREATE TABLE AgLibraryFolderStackImage (id_local INTEGER PRIMARY KEY, stack INTEGER, image INTEGER, position INTEGER)"
            )
            cur.executemany(
                "INSERT INTO AgLibraryFolderStackImage (id_local, stack, image, position) VALUES (?, ?, ?, ?)",
                [
                    (1, 77, 201, 1),
                    (2, 77, 202, 2),
                    (3, 88, 203, 1),
                ],
            )
            conn.commit()
        finally:
            conn.close()

        adapter = LightroomCatalogAdapter()
        summary = adapter.load_catalog_readonly(str(lrcat_path))
        assert summary["indexed_count"] == 3
        assert summary["stack_leader_count"] == 1
        assert adapter.get_status()["stack_leader_count"] == 1

        leader_path = str(photos_dir / "shot_leader.CR3")
        member_path = str(photos_dir / "shot_member.CR3")
        single_path = str(photos_dir / "shot_single.CR3")

        meta_leader = adapter.lookup(leader_path)
        meta_member = adapter.lookup(member_path)
        meta_single = adapter.lookup(single_path)
        assert meta_leader is not None and meta_leader.is_stack_leader is True
        assert meta_member is not None and meta_member.is_stack_leader is False
        assert meta_single is not None and meta_single.is_stack_leader is False

        # Ranking check: Stack leader (even unedited) outranks a normal edited duplicate with same rating/pick
        metas = [
            {
                "path": member_path,
                "name": "shot_member.CR3",
                "size": 30_000_000,
                "lr_rating": 3,
                "lr_pick": 0,
                "lr_edited": True,
                "is_stack_leader": False,
                "lr_stack_leader": False,
            },
            {
                "path": leader_path,
                "name": "shot_leader.CR3",
                "size": 30_000_000,
                "lr_rating": 3,
                "lr_pick": 0,
                "lr_edited": False,
                "is_stack_leader": True,
                "lr_stack_leader": True,
            },
        ]
        assert choose_best_index(metas, mode="similar") == 1

    def test_darktable_pragma_user_version_and_group_leader(self, tmp_path):
        from backend.catalog_bridge import DarktableCatalogAdapter

        photos_dir = tmp_path / "dt_group_photos"
        photos_dir.mkdir()
        db_path = tmp_path / "library.db"

        _build_synthetic_darktable_db(
            db_path,
            str(photos_dir),
            [
                {"id": 10, "filename": "burst_leader.ARW", "flags": 3},
                {"id": 11, "filename": "burst_member.ARW", "flags": 3},
                {"id": 12, "filename": "singleton.ARW", "flags": 3},
            ],
        )

        # Set PRAGMA user_version = 42 and add group_id column
        conn = sqlite3.connect(str(db_path))
        try:
            cur = conn.cursor()
            cur.execute("PRAGMA user_version = 42")
            cur.execute("ALTER TABLE images ADD COLUMN group_id INTEGER DEFAULT 0")
            cur.execute("UPDATE images SET group_id = 10 WHERE id IN (10, 11)")
            cur.execute("UPDATE images SET group_id = 12 WHERE id = 12")
            conn.commit()
        finally:
            conn.close()

        adapter = DarktableCatalogAdapter()
        summary = adapter.load_catalog_readonly(str(db_path))
        assert summary["schema_version"] == 42
        assert summary["stack_leader_count"] == 1
        status = adapter.get_status()
        assert status["schema_version"] == 42
        assert status["stack_leader_count"] == 1

        meta_leader = adapter.lookup(str(photos_dir / "burst_leader.ARW"))
        meta_member = adapter.lookup(str(photos_dir / "burst_member.ARW"))
        meta_single = adapter.lookup(str(photos_dir / "singleton.ARW"))

        assert meta_leader is not None and meta_leader.is_stack_leader is True
        assert meta_member is not None and meta_member.is_stack_leader is False
        assert meta_single is not None and meta_single.is_stack_leader is False

    def test_catalog_refresh_endpoint(self, isolated_api_client, tmp_path):
        client, _ = isolated_api_client
        photos_dir = tmp_path / "refresh_photos"
        photos_dir.mkdir()
        db_path = tmp_path / "library.db"

        _build_synthetic_darktable_db(
            db_path,
            str(photos_dir),
            [
                {"id": 1, "filename": "img_1.CR3", "flags": 4},
            ],
        )

        r_conn = client.post(
            "/api/catalog/connect",
            json={"provider": "darktable", "catalog_path": str(db_path)},
        )
        assert r_conn.status_code == 200
        assert r_conn.json()["indexed_count"] == 1

        # Add a second image directly to the DB to verify refresh picks up fresh counts
        conn = sqlite3.connect(str(db_path))
        try:
            conn.execute(
                "INSERT INTO images (id, film_id, filename, flags, version) VALUES (2, 1, 'img_2.CR3', 5, 0)"
            )
            conn.commit()
        finally:
            conn.close()

        r_ref = client.post(
            "/api/catalog/refresh",
            json={"provider": "darktable"},
        )
        assert r_ref.status_code == 200
        ref_data = r_ref.json()
        assert ref_data["ok"] is True
        assert ref_data["refreshed"] is True
        assert ref_data["connected"] is True
        assert ref_data["indexed_count"] == 2
        assert ref_data["rated_count"] == 2

    def test_install_darktable_lua_bridge_unit_and_endpoint_isolated(
        self, isolated_api_client, tmp_path, monkeypatch
    ):
        from backend.catalog_bridge import install_darktable_lua_bridge

        client, _ = isolated_api_client
        fake_plugin_dir = tmp_path / "dt_plugin"
        fake_plugin_dir.mkdir()
        (fake_plugin_dir / "dupfinder_bridge.lua").write_text("-- stub lua\n", encoding="utf-8")

        # 1. Direct unit test with existing luarc -> backup + 2 forward-slash lines, UTF-8 without BOM
        fake_dt_dir = tmp_path / "dt_config"
        fake_dt_dir.mkdir()
        luarc_file = fake_dt_dir / "luarc"
        luarc_file.write_text("-- existing user config\nrequire 'other_script'\n", encoding="utf-8")

        res1 = install_darktable_lua_bridge(
            plugin_dir=str(fake_plugin_dir),
            luarc_path=str(luarc_file),
        )
        assert res1["ok"] is True
        assert res1["already_installed"] is False
        assert res1["backup_path"] is not None
        assert os.path.isfile(res1["backup_path"])
        assert os.path.basename(res1["backup_path"]).startswith("luarc.bak.")

        raw_bytes = luarc_file.read_bytes()
        assert not raw_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 without BOM
        content = raw_bytes.decode("utf-8")
        assert "-- existing user config" in content
        expected_fwd = os.path.normpath(os.path.abspath(str(fake_plugin_dir))).replace("\\", "/").rstrip("/")
        assert f'package.path = package.path .. ";{expected_fwd}/?.lua"' in content
        assert 'require "dupfinder_bridge"' in content
        assert "\\" not in f'package.path = package.path .. ";{expected_fwd}/?.lua"'

        # 2. Second call is strictly idempotent -> already_installed: True, no duplicate lines
        res2 = install_darktable_lua_bridge(
            plugin_dir=str(fake_plugin_dir),
            luarc_path=str(luarc_file),
        )
        assert res2["ok"] is True
        assert res2["already_installed"] is True
        assert res2["backup_path"] is None
        content_after = luarc_file.read_text(encoding="utf-8")
        assert content_after.count('require "dupfinder_bridge"') == 1
        assert content_after.count("package.path = package.path") == 1

        # 3. API endpoint POST /api/catalog/install-lua-bridge strictly isolated via monkeypatch
        fake_localappdata = tmp_path / "isolated_localappdata"
        fake_localappdata.mkdir()
        monkeypatch.setenv("LOCALAPPDATA", str(fake_localappdata))
        monkeypatch.setattr(server_mod, "DARKTABLE_PLUGIN_DIR", str(fake_plugin_dir))

        api_luarc = fake_localappdata / "darktable" / "luarc"
        api_luarc.parent.mkdir(parents=True, exist_ok=True)
        api_luarc.write_text("-- pre-existing api luarc\n", encoding="utf-8")

        r_api_1 = client.post("/api/catalog/install-lua-bridge")
        assert r_api_1.status_code == 200
        d1 = r_api_1.json()
        assert d1["ok"] is True
        assert d1["already_installed"] is False
        assert os.path.normpath(d1["luarc_path"]) == os.path.normpath(str(api_luarc))
        assert d1["backup_path"] is not None and os.path.isfile(d1["backup_path"])

        r_api_2 = client.post("/api/catalog/install-lua-bridge")
        assert r_api_2.status_code == 200
        d2 = r_api_2.json()
        assert d2["ok"] is True
        assert d2["already_installed"] is True
        assert api_luarc.read_text(encoding="utf-8").count('require "dupfinder_bridge"') == 1

    def test_lua_plugins_v860_smoke_check(self):
        repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        dt_lua = os.path.join(repo_root, "darktable_plugin", "dupfinder_bridge.lua")
        lr_lua = os.path.join(
            repo_root,
            "lightroom_plugin",
            "DupFinderPro.lrplugin",
            "ImportRejects.lua",
        )

        assert os.path.isfile(dt_lua)
        dt_text = open(dt_lua, "r", encoding="utf-8").read()
        assert "dt.gui.selection" in dt_text
        assert "combobox" in dt_text
        assert "check_button" in dt_text

        assert os.path.isfile(lr_lua)
        lr_text = open(lr_lua, "r", encoding="utf-8").read()
        assert "presentModalDialog" in lr_text


class TestWebApiV880MemoryAndCleanup:
    def test_thumbnail_cache_byte_cap_and_clear_thumb_caches(
        self, isolated_api_client, monkeypatch
    ):
        client, _ = isolated_api_client
        ctx = client.app.state.ctx

        # Default v9.13.2 memory limits (ThumbnailLoader PIL cache disabled to eliminate double RAM caching alongside 24 MB thumb + 16 MB preview JPEG caches)
        assert ctx.thumbnail_loader.max_cache_items == 0
        assert ctx._thumb_bytes_max_bytes == 24 * 1024 * 1024
        assert ctx._preview_bytes_max_bytes == 16 * 1024 * 1024

        # Patch byte cap to 1024 bytes to deterministically test LRU eviction
        monkeypatch.setattr(ctx, "_thumb_bytes_max_bytes", 1024)
        ctx.clear_thumb_caches()
        assert len(ctx._thumb_bytes_cache) == 0
        assert ctx._thumb_bytes_total == 0

        # Insert 4 x 400-byte entries -> exceeds 1024 bytes, oldest entries evicted
        ctx.put_thumb_bytes(("img_a.jpg", 128), b"a" * 400)
        ctx.put_thumb_bytes(("img_b.jpg", 128), b"b" * 400)
        assert ctx._thumb_bytes_total == 800
        assert len(ctx._thumb_bytes_cache) == 2

        # Access img_a so img_b becomes LRU
        assert ctx.get_thumb_bytes(("img_a.jpg", 128)) == b"a" * 400

        ctx.put_thumb_bytes(("img_c.jpg", 128), b"c" * 400)
        assert ctx._thumb_bytes_total <= ctx._thumb_bytes_max_bytes
        assert ctx._thumb_bytes_total == 800
        assert ctx.get_thumb_bytes(("img_b.jpg", 128)) is None
        assert ctx.get_thumb_bytes(("img_a.jpg", 128)) == b"a" * 400
        assert ctx.get_thumb_bytes(("img_c.jpg", 128)) == b"c" * 400

        # Overwriting existing key updates byte total accurately
        ctx.put_thumb_bytes(("img_c.jpg", 128), b"x" * 600)
        assert ctx._thumb_bytes_total <= ctx._thumb_bytes_max_bytes
        assert ctx._thumb_bytes_total == 1000

        # clear_thumb_caches empties both dict and byte counter
        ctx.clear_thumb_caches()
        assert len(ctx._thumb_bytes_cache) == 0
        assert ctx._thumb_bytes_total == 0

    def test_onnx_session_release_hooks_and_ctx_shutdown(self, isolated_api_client):
        import backend.auto_tagger as auto_tagger_mod
        from backend.auto_tagger import release_auto_tagger_memory
        from backend.face_culling import (
            EyeLandmarkAnalyzer,
            YuNetDetector,
            release_face_sessions,
        )
        from backend.text_search import ClipTextEncoder, release_text_encoder

        class _DummyClosable:
            def __init__(self) -> None:
                self.closed = False

            def close(self) -> None:
                self.closed = True

        dummy_yunet: Any = _DummyClosable()
        dummy_landmark: Any = _DummyClosable()
        dummy_encoder: Any = _DummyClosable()
        dummy_matrix: Any = (["tag"], None)

        with YuNetDetector._lock:
            YuNetDetector._instances["__test_dummy__"] = dummy_yunet
        with EyeLandmarkAnalyzer._lock:
            EyeLandmarkAnalyzer._instances["__test_dummy__"] = dummy_landmark
        with ClipTextEncoder._instances_lock:
            ClipTextEncoder._instances.add(dummy_encoder)
        with auto_tagger_mod._MATRIX_LOCK:
            auto_tagger_mod._TAG_MATRIX_CACHE[("__test_dummy__", "de")] = dummy_matrix

        try:
            # 1. release_face_sessions closes & clears YuNet + EyeLandmark caches
            release_face_sessions()
            assert dummy_yunet.closed is True
            assert dummy_landmark.closed is True
            assert len(YuNetDetector._instances) == 0
            assert len(EyeLandmarkAnalyzer._instances) == 0

            # 2. release_text_encoder closes live ClipTextEncoder instances
            release_text_encoder()
            assert dummy_encoder.closed is True

            # 3. release_auto_tagger_memory clears tag matrix cache and releases text encoder
            dummy_encoder_2: Any = _DummyClosable()
            with ClipTextEncoder._instances_lock:
                ClipTextEncoder._instances.add(dummy_encoder_2)
            release_auto_tagger_memory()
            assert len(auto_tagger_mod._TAG_MATRIX_CACHE) == 0
            assert dummy_encoder_2.closed is True

            # 4. ctx.shutdown() runs cleanly and clears thumbnail caches + sessions
            client, _ = isolated_api_client
            ctx = client.app.state.ctx
            ctx.put_thumb_bytes(("shutdown_test.jpg", 64), b"z" * 256)
            assert ctx._thumb_bytes_total == 256
            ctx.shutdown()
            assert ctx.is_closing() is True
            assert len(ctx._thumb_bytes_cache) == 0
            assert ctx._thumb_bytes_total == 0
        finally:
            with YuNetDetector._lock:
                YuNetDetector._instances.pop("__test_dummy__", None)
            with EyeLandmarkAnalyzer._lock:
                EyeLandmarkAnalyzer._instances.pop("__test_dummy__", None)
            with auto_tagger_mod._MATRIX_LOCK:
                auto_tagger_mod._TAG_MATRIX_CACHE.pop(("__test_dummy__", "de"), None)


class TestWebApiV881BestReasonAndFatalDialog:
    def test_explain_best_reason_unit(self):
        from web_api.ranking import explain_best_reason

        # 1. Eye Sharpness
        eye_sharp_metas = [
            {"name": "a.jpg", "face_count": 1, "any_eyes_closed": False, "primary_eye_sharpness": 418.2},
            {"name": "b.jpg", "face_count": 1, "any_eyes_closed": False, "primary_eye_sharpness": 290.4},
        ]
        r_eye_sharp = explain_best_reason(eye_sharp_metas, 0, "similar")
        assert "Eye Sharpness" in r_eye_sharp
        assert "418" in r_eye_sharp
        assert "290" in r_eye_sharp

        # 2. Eyes Open (runner-up blinked)
        eyes_open_metas = [
            {"name": "a.jpg", "face_count": 1, "any_eyes_closed": False, "primary_eye_sharpness": 200.0},
            {"name": "b.jpg", "face_count": 1, "any_eyes_closed": True, "primary_eye_sharpness": 500.0},
        ]
        r_eyes_open = explain_best_reason(eyes_open_metas, 0, "similar")
        assert "Eyes Open" in r_eyes_open

        # 3. Catalog Rating (5 vs 3)
        rating_metas = [
            {"name": "a.jpg", "lr_rating": 5},
            {"name": "b.jpg", "lr_rating": 3},
        ]
        r_rating = explain_best_reason(rating_metas, 0, "similar")
        assert "Catalog Rating" in r_rating
        assert "5" in r_rating
        assert "3" in r_rating

        # 4. Quality Score (84 vs 71)
        quality_metas = [
            {"name": "a.jpg", "quality_score": 84.0},
            {"name": "b.jpg", "quality_score": 71.0},
        ]
        r_quality = explain_best_reason(quality_metas, 0, "similar")
        assert "Quality Score" in r_quality
        assert "84" in r_quality
        assert "71" in r_quality

        # 5. Protected reference folder
        protected_metas = [
            {"name": "a.jpg", "is_protected": True, "quality_score": 40.0},
            {"name": "b.jpg", "is_protected": False, "quality_score": 95.0},
        ]
        r_protected = explain_best_reason(protected_metas, 0, "similar")
        assert "Protected reference folder" in r_protected

        # 6. Audio mode (Lossless Audio)
        audio_metas = [
            {"name": "track.flac", "lossless": True, "bitrate": 900},
            {"name": "track.mp3", "lossless": False, "bitrate": 320},
        ]
        r_audio = explain_best_reason(audio_metas, 0, "audio")
        assert "Lossless Audio" in r_audio

    def test_best_reason_in_api_results(self, isolated_api_client, synthetic_images_dir):
        client, _ = isolated_api_client
        root = str(synthetic_images_dir["root"])

        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [root],
                "mode": "similar",
                "similar_algo": "dHash",
                "threshold": 8,
            },
        )
        assert r_start.status_code == 200
        status = _wait_for_scan_done(client)
        assert status["total_sets"] >= 1

        r_res = client.get("/api/results", params={"page": 1, "page_size": 10})
        assert r_res.status_code == 200
        sets = r_res.json()["sets"]
        assert len(sets) >= 1

        for dup_set in sets:
            best_idx = dup_set["best_index"]
            metas = dup_set["metas"]
            assert len(metas) >= 2
            for idx, meta in enumerate(metas):
                assert "best_reason" in meta
                if idx == best_idx:
                    assert meta["is_best"] is True
                    assert isinstance(meta["best_reason"], str) and len(meta["best_reason"]) > 0
                else:
                    assert meta["is_best"] is False
                    assert meta["best_reason"] == ""

    def test_show_fatal_error_dialog_stderr_fallback(self, monkeypatch, capsys):
        import main as main_mod

        monkeypatch.setattr(os, "name", "posix")
        main_mod._show_fatal_error_dialog("Startup Error", "Local server failed to start")
        captured = capsys.readouterr()
        assert "Startup Error" in captured.err
        assert "Local server failed to start" in captured.err










