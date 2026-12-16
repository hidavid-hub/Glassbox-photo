"""Comprehensive test suite for DupFinder Pro v8.9.0 ('Smart Discovery & Offline Geo').

Covers:
1. Compound & Negative AI Keyword Queries (`parse_compound_query`, `score_compound_query_embeddings`, API 400 guard)
2. 100% Offline GPS Reverse-Geocoding (`backend/geo_tagger.py`, `release_geo_index`, `ctx.shutdown`, settings)
3. 'Best N' Story / Highlight Picker (`select_highlights_mmr`, `POST /api/highlights/pick`, `mode="highlights"` scan)
"""

from __future__ import annotations

import json
import os
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

import backend.catalog_bridge as catalog_mod
import backend.commands as commands_mod
import backend.geo_tagger as geo_mod
import backend.lightroom_bridge as lr_mod
import config as config_mod
import web_api.server as server_mod
from backend.geo_tagger import release_geo_index, reverse_geocode
from backend.highlight_picker import select_highlights_mmr
from backend.text_search import parse_compound_query, score_compound_query_embeddings
from web_api.server import create_app


def _wait_for_scan_done(client: TestClient, timeout: float = 20.0) -> dict:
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
def discovery_client(tmp_path, monkeypatch):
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

    app = create_app()
    with TestClient(app) as client:
        yield client, {
            "tmp_path": tmp_path,
            "settings_file": settings_file,
        }


def _make_sample_photos(folder, count: int = 5) -> list[str]:
    folder.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    palettes = [
        ((20, 90, 210), (240, 220, 60)),
        ((210, 60, 40), (30, 30, 30)),
        ((30, 170, 80), (250, 250, 250)),
        ((160, 50, 190), (255, 190, 80)),
        ((40, 40, 50), (180, 230, 255)),
    ]
    base_ts = 1_700_000_000
    for idx in range(count):
        bg, fg = palettes[idx % len(palettes)]
        img = Image.new("RGB", (96, 96), bg)
        draw = ImageDraw.Draw(img)
        if idx % 2 == 0:
            draw.rectangle([12 + idx * 4, 12, 80, 80], outline=fg, width=4)
            draw.line([0, 95, 95, 0], fill=fg, width=3)
        else:
            draw.ellipse([16, 16, 80, 80], fill=fg)
            draw.rectangle([28, 28, 68, 68], outline=bg, width=3)
        p = folder / f"photo_{idx:02d}.jpg"
        img.save(p, format="JPEG", quality=92)
        ts = base_ts + idx * 3600
        os.utime(p, (ts, ts))
        paths.append(str(p))
    return paths


class TestCompoundKeywordQueries:
    def test_parse_compound_query_de_positive_and_negative(self):
        parsed = parse_compound_query("Strand +Sonnenuntergang -Menschen")
        assert parsed["positive_terms"] == ["Strand", "Sonnenuntergang"]
        assert parsed["negative_terms"] == ["Menschen"]

        pos_en = [t.lower() for t in parsed["positive_en"]]
        neg_en = [t.lower() for t in parsed["negative_en"]]
        assert any("beach" in t for t in pos_en)
        assert any("sunset" in t for t in pos_en)
        assert any(("people" in t or "person" in t) for t in neg_en)

    def test_parse_compound_query_quoted_phrases(self):
        parsed = parse_compound_query('+"golden hour" -"birthday cake"')
        assert parsed["positive_terms"] == ["golden hour"]
        assert parsed["negative_terms"] == ["birthday cake"]
        assert parsed["positive_en"] == ["golden hour"]
        assert parsed["negative_en"] == ["birthday cake"]

    def test_parse_compound_query_negative_only_raises_and_api_returns_400(
        self, discovery_client, tmp_path
    ):
        with pytest.raises(ValueError):
            parse_compound_query("-Menschen")

        client, _ = discovery_client
        scan_dir = tmp_path / "kw_neg_only"
        _make_sample_photos(scan_dir, count=2)

        resp = client.post(
            "/api/scan/start",
            json={
                "folders": [str(scan_dir)],
                "mode": "keywords",
                "query_text": "-Menschen",
            },
        )
        assert resp.status_code == 400

    def test_score_compound_query_embeddings_penalty_and_conjunction(self):
        # Unit basis vectors in 4D: e0 = A, e1 = B, e2 = C (unrelated)
        vec_a = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        vec_b = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        vec_ab = np.array([1.0, 1.0, 0.0, 0.0], dtype=np.float32)
        vec_ab /= np.linalg.norm(vec_ab)

        # Case 1: A -B -> image close to A+B is penalized vs pure A
        imgs_neg = np.vstack([vec_a, vec_ab, vec_b]).astype(np.float32)
        scores_neg = score_compound_query_embeddings(
            imgs_neg,
            pos_vecs=vec_a.reshape(1, -1),
            neg_vecs=vec_b.reshape(1, -1),
        )
        assert scores_neg.shape == (3,)
        assert scores_neg[0] > scores_neg[1] > scores_neg[2]
        # Verify meaningful penalty on image near B (img 2 has dot(img, B) == 1.0)
        assert scores_neg[2] < -0.3

        # Case 2: A +B -> image matching both A and B outranks image matching only A
        imgs_pos = np.vstack([vec_a, vec_ab]).astype(np.float32)
        scores_pos = score_compound_query_embeddings(
            imgs_pos,
            pos_vecs=np.vstack([vec_a, vec_b]),
            neg_vecs=None,
        )
        assert scores_pos.shape == (2,)
        assert scores_pos[1] > scores_pos[0]


class TestOfflineGeoTagging:
    def test_reverse_geocode_bern_switzerland(self):
        res = reverse_geocode(46.9480, 7.4474)
        assert res is not None
        assert res["city"] == "Bern"
        assert res["country"] == "Switzerland"
        assert res["tag"] == "dupfinder|place|Switzerland|Bern"
        assert res["distance_km"] <= 5.0

    def test_reverse_geocode_ocean_and_invalid_coords_return_none(self):
        # Null Island (middle of Atlantic Ocean) -> None
        assert reverse_geocode(0.0, 0.0) is None
        # Out-of-range coordinates -> None
        assert reverse_geocode(999.0, 0.0) is None
        assert reverse_geocode(0.0, -999.0) is None
        # Non-finite / bool coordinates -> None
        assert reverse_geocode(float("nan"), 7.4474) is None
        assert reverse_geocode(True, 7.4474) is None  # type: ignore[arg-type]

    def test_reverse_geocode_missing_db_graceful_fallback(self, tmp_path):
        missing_db = str(tmp_path / "missing.json.gz")
        assert reverse_geocode(46.9480, 7.4474, db_path=missing_db) is None

    def test_release_geo_index_and_ctx_shutdown_clear_cache(self, discovery_client):
        # Populate geo index cache
        res = reverse_geocode(46.9480, 7.4474)
        assert res is not None
        assert len(geo_mod._GEO_CACHE) >= 1

        # Direct release_geo_index() empties cache
        release_geo_index()
        assert len(geo_mod._GEO_CACHE) == 0

        # Populate again and verify ctx.shutdown() clears it cleanly
        assert reverse_geocode(46.9480, 7.4474) is not None
        assert len(geo_mod._GEO_CACHE) >= 1

        client, _ = discovery_client
        client.app.state.ctx.shutdown()
        assert len(geo_mod._GEO_CACHE) == 0

    def test_settings_patch_auto_tag_include_location_persists(self, discovery_client):
        client, info = discovery_client

        r_patch = client.patch("/api/settings", json={"auto_tag_include_location": False})
        assert r_patch.status_code == 200
        assert r_patch.json()["auto_tag_include_location"] is False

        r_get = client.get("/api/settings")
        assert r_get.status_code == 200
        assert r_get.json()["auto_tag_include_location"] is False

        saved = json.loads(info["settings_file"].read_text(encoding="utf-8"))
        assert saved["auto_tag_include_location"] is False


class TestHighlightPicker:
    def test_select_highlights_mmr_diversity_chronological_and_pick_reason(self):
        # 2 clusters of near-identical vectors + 1 unique vector
        e0 = np.array([1.0, 0.0, 0.0, 0.0], dtype=np.float32)
        e0_near = np.array([0.99, 0.14, 0.0, 0.0], dtype=np.float32)
        e1 = np.array([0.0, 1.0, 0.0, 0.0], dtype=np.float32)
        e1_near = np.array([0.0, 0.99, 0.14, 0.0], dtype=np.float32)
        e2_unique = np.array([0.0, 0.0, 1.0, 0.0], dtype=np.float32)

        candidates = [
            {"path": "c0_a.jpg", "quality_score": 95.0, "sharpness": 500.0, "mtime": 1700005000.0},
            {"path": "c0_b.jpg", "quality_score": 94.0, "sharpness": 490.0, "mtime": 1700001000.0},
            {"path": "c1_a.jpg", "quality_score": 90.0, "sharpness": 480.0, "mtime": 1700004000.0},
            {"path": "c1_b.jpg", "quality_score": 89.0, "sharpness": 470.0, "mtime": 1700002000.0},
            {"path": "unique.jpg", "quality_score": 85.0, "sharpness": 460.0, "mtime": 1700003000.0},
        ]
        embs = np.vstack([e0, e0_near, e1, e1_near, e2_unique]).astype(np.float32)

        picked = select_highlights_mmr(
            candidates,
            embs,
            count=3,
            diversity=0.8,
            exclude_blinks=False,
            exclude_blurry=False,
        )
        assert len(picked) == 3
        picked_paths = [p["path"] for p in picked]
        # High diversity picks one representative from each distinct visual cluster
        assert set(picked_paths) == {"c0_a.jpg", "c1_a.jpg", "unique.jpg"}
        # Chronological sorting by ascending mtime
        mtimes = [p["mtime"] for p in picked]
        assert mtimes == sorted(mtimes)
        # Non-empty pick_reason on every selected highlight
        assert all(isinstance(p.get("pick_reason"), str) and p["pick_reason"].strip() for p in picked)

    def test_select_highlights_mmr_excludes_blinks_and_blurry(self):
        embs = np.eye(6, dtype=np.float32)
        candidates = [
            {"path": "blink.jpg", "quality_score": 99.0, "sharpness": 900.0, "any_eyes_closed": True, "mtime": 100.0},
            {"path": "blurry.jpg", "quality_score": 98.0, "sharpness": 5.0, "any_eyes_closed": False, "mtime": 200.0},
            {"path": "sharp_1.jpg", "quality_score": 88.0, "sharpness": 400.0, "any_eyes_closed": False, "mtime": 300.0},
            {"path": "sharp_2.jpg", "quality_score": 86.0, "sharpness": 500.0, "any_eyes_closed": False, "mtime": 400.0},
            {"path": "sharp_3.jpg", "quality_score": 84.0, "sharpness": 600.0, "any_eyes_closed": False, "mtime": 500.0},
            {"path": "sharp_4.jpg", "quality_score": 82.0, "sharpness": 700.0, "any_eyes_closed": False, "mtime": 600.0},
        ]

        picked = select_highlights_mmr(
            candidates,
            embs,
            count=3,
            diversity=0.5,
            exclude_blinks=True,
            exclude_blurry=True,
        )
        assert len(picked) == 3
        picked_paths = {p["path"] for p in picked}
        assert "blink.jpg" not in picked_paths
        assert "blurry.jpg" not in picked_paths
        assert all(isinstance(p.get("pick_reason"), str) and p["pick_reason"].strip() for p in picked)

    def test_select_highlights_mmr_clip_compression_and_burst_suppression(self):
        # Simulate real CLIP ViT-B/32 cosine compression: all vectors share a strong
        # common component so inter-scene similarities are ~0.68 and burst similarities ~0.97
        base = np.array([0.82, 0.0, 0.0, 0.0, 0.0], dtype=np.float32)
        scene_a1 = base + np.array([0.0, 0.57, 0.0, 0.0, 0.0], dtype=np.float32)
        scene_a2 = base + np.array([0.0, 0.56, 0.04, 0.0, 0.0], dtype=np.float32)
        scene_a3 = base + np.array([0.0, 0.55, 0.06, 0.0, 0.0], dtype=np.float32)
        scene_b = base + np.array([0.0, 0.0, 0.57, 0.0, 0.0], dtype=np.float32)
        scene_c = base + np.array([0.0, 0.0, 0.0, 0.57, 0.0], dtype=np.float32)

        candidates = [
            {"path": "burst_1.jpg", "quality_score": 96.0, "sharpness": 600.0, "mtime": 1700000000.0},
            {"path": "burst_2.jpg", "quality_score": 95.5, "sharpness": 595.0, "mtime": 1700000002.0},
            {"path": "burst_3.jpg", "quality_score": 95.0, "sharpness": 590.0, "mtime": 1700000004.0},
            {"path": "scene_b.jpg", "quality_score": 82.0, "sharpness": 500.0, "mtime": 1700003600.0},
            {"path": "scene_c.jpg", "quality_score": 80.0, "sharpness": 490.0, "mtime": 1700007200.0},
        ]
        embs = np.vstack([scene_a1, scene_a2, scene_a3, scene_b, scene_c]).astype(np.float32)

        picked = select_highlights_mmr(
            candidates,
            embs,
            count=3,
            diversity=0.5,
            exclude_blinks=False,
            exclude_blurry=False,
        )
        picked_paths = {p["path"] for p in picked}
        # Even at moderate diversity=0.5, calibrated MMR + scene-first must pick 1 from each scene
        assert picked_paths == {"burst_1.jpg", "scene_b.jpg", "scene_c.jpg"}

    def test_select_highlights_mmr_adaptive_blur_keeps_all_sharp_photos(self):
        embs = np.eye(5, dtype=np.float32)
        candidates = [
            {"path": f"sharp_{i}.jpg", "quality_score": 85.0 + i, "sharpness": 420.0 + i * 30.0, "mtime": 1000.0 + i * 100.0}
            for i in range(5)
        ]
        picked = select_highlights_mmr(
            candidates,
            embs,
            count=5,
            diversity=0.5,
            exclude_blinks=True,
            exclude_blurry=True,
        )
        # Adaptive blur floor must NOT discard sharp photos just to drop a 25% quartile
        assert len(picked) == 5

    def test_api_highlights_pick_and_scan_mode_highlights(self, discovery_client, tmp_path):
        client, _ = discovery_client
        photo_dir = tmp_path / "highlights_album"
        photo_paths = _make_sample_photos(photo_dir, count=5)

        # Register folder in scope for direct /api/highlights/pick call
        client.app.state.ctx.folders = [str(photo_dir)]

        r_pick = client.post(
            "/api/highlights/pick",
            json={
                "paths": photo_paths,
                "count": 3,
                "diversity": 0.6,
                "exclude_blinks": True,
                "exclude_blurry": True,
            },
        )
        assert r_pick.status_code == 200
        pick_data = r_pick.json()
        assert pick_data["ok"] is True
        assert pick_data["count"] == 3
        assert len(pick_data["items"]) == 3
        assert all(
            isinstance(item.get("pick_reason"), str) and item["pick_reason"].strip()
            for item in pick_data["items"]
        )

        # Full scan flow with mode="highlights"
        r_start = client.post(
            "/api/scan/start",
            json={
                "folders": [str(photo_dir)],
                "mode": "highlights",
                "highlight_count": 3,
                "highlight_diversity": 0.5,
                "highlight_exclude_blinks": True,
                "highlight_exclude_blurry": True,
            },
        )
        assert r_start.status_code == 200
        assert r_start.json()["started"] is True

        status = _wait_for_scan_done(client)
        assert status["mode"] == "highlights"
        assert status["error"] is None
        assert status["total_sets"] >= 1

        r_res = client.get("/api/results", params={"page": 1, "page_size": 10})
        assert r_res.status_code == 200
        res_data = r_res.json()
        assert res_data["mode"] == "highlights"
        assert res_data["total_sets"] >= 1
        metas = res_data["sets"][0]["metas"]
        assert len(metas) == 3
        assert all(isinstance(m.get("pick_reason"), str) and m["pick_reason"].strip() for m in metas)


class TestCopyToFolderV891:
    def test_copy_files_command_collision_safe_sidecars_undo_redo(self, tmp_path):
        from backend.commands import CopyFilesCommand

        sub1 = tmp_path / "sub1"
        sub2 = tmp_path / "sub2"
        target_dir = tmp_path / "selected_export"
        sub1.mkdir()
        sub2.mkdir()

        img1 = sub1 / "IMG_0001.jpg"
        img2 = sub2 / "IMG_0001.jpg"
        xmp1 = sub1 / "IMG_0001.jpg.xmp"
        xmp2 = sub2 / "IMG_0001.jpg.xmp"

        img1_bytes = b"\xff\xd8\xff\xe0PHOTO_FROM_SUB1"
        img2_bytes = b"\xff\xd8\xff\xe0PHOTO_FROM_SUB2"
        xmp1_text = "<x:xmpmeta>sub1-sidecar</x:xmpmeta>"
        xmp2_text = "<x:xmpmeta>sub2-sidecar</x:xmpmeta>"

        img1.write_bytes(img1_bytes)
        img2.write_bytes(img2_bytes)
        xmp1.write_text(xmp1_text, encoding="utf-8")
        xmp2.write_text(xmp2_text, encoding="utf-8")

        cmd = CopyFilesCommand(
            file_paths=[str(img1), str(img2)],
            target_dir=str(target_dir),
            organize_by_date=False,
            sync_xmp=True,
        )
        assert cmd.execute() is True
        assert cmd.copied_count == 2
        assert cmd.sidecars_copied_count == 2

        dst_img1 = target_dir / "IMG_0001.jpg"
        dst_img2 = target_dir / "IMG_0001 (1).jpg"
        dst_xmp1 = target_dir / "IMG_0001.jpg.xmp"
        dst_xmp2 = target_dir / "IMG_0001 (1).jpg.xmp"

        assert dst_img1.is_file() and dst_img1.read_bytes() == img1_bytes
        assert dst_img2.is_file() and dst_img2.read_bytes() == img2_bytes
        assert dst_xmp1.is_file() and dst_xmp1.read_text(encoding="utf-8") == xmp1_text
        assert dst_xmp2.is_file() and dst_xmp2.read_text(encoding="utf-8") == xmp2_text

        # Originals must remain 100% untouched
        assert img1.is_file() and img1.read_bytes() == img1_bytes
        assert img2.is_file() and img2.read_bytes() == img2_bytes
        assert xmp1.is_file() and xmp1.read_text(encoding="utf-8") == xmp1_text
        assert xmp2.is_file() and xmp2.read_text(encoding="utf-8") == xmp2_text

        # undo() removes only the newly created copies; originals stay intact
        assert cmd.undo() is True
        assert not dst_img1.exists()
        assert not dst_img2.exists()
        assert not dst_xmp1.exists()
        assert not dst_xmp2.exists()
        assert img1.is_file() and img1.read_bytes() == img1_bytes
        assert img2.is_file() and img2.read_bytes() == img2_bytes
        assert xmp1.is_file() and xmp1.read_text(encoding="utf-8") == xmp1_text
        assert xmp2.is_file() and xmp2.read_text(encoding="utf-8") == xmp2_text

        # redo() recreates all copies identically
        assert cmd.redo() is True
        assert cmd.copied_count == 2
        assert cmd.sidecars_copied_count == 2
        assert dst_img1.is_file() and dst_img1.read_bytes() == img1_bytes
        assert dst_img2.is_file() and dst_img2.read_bytes() == img2_bytes
        assert dst_xmp1.is_file() and dst_xmp1.read_text(encoding="utf-8") == xmp1_text
        assert dst_xmp2.is_file() and dst_xmp2.read_text(encoding="utf-8") == xmp2_text

    def test_api_copy_to_folder_protected_undo_and_empty_guard(self, discovery_client, tmp_path):
        client, _ = discovery_client
        protected_dir = tmp_path / "protected_archive"
        normal_dir = tmp_path / "normal_shoot"
        target_dir = tmp_path / "copied_picks"
        protected_dir.mkdir()
        normal_dir.mkdir()

        prot_img = protected_dir / "IMG_0001.jpg"
        prot_xmp = protected_dir / "IMG_0001.jpg.xmp"
        norm_img = normal_dir / "IMG_0001.jpg"

        prot_bytes = b"\xff\xd8\xff\xe0PROTECTED_MASTER"
        norm_bytes = b"\xff\xd8\xff\xe0NORMAL_PHOTO"
        prot_xmp_text = "<x:xmpmeta>protected-sidecar</x:xmpmeta>"

        prot_img.write_bytes(prot_bytes)
        prot_xmp.write_text(prot_xmp_text, encoding="utf-8")
        norm_img.write_bytes(norm_bytes)

        client.app.state.ctx.folders = [str(protected_dir), str(normal_dir)]
        client.app.state.ctx.protected_folders = [str(protected_dir)]

        # Empty paths -> 400
        r_empty = client.post(
            "/api/actions/copy-to-folder",
            json={"paths": [], "target_dir": str(target_dir)},
        )
        assert r_empty.status_code == 400

        # Valid in-scope paths including protected folder file (copy is read-only!)
        r_copy = client.post(
            "/api/actions/copy-to-folder",
            json={
                "paths": [str(prot_img), str(norm_img)],
                "target_dir": str(target_dir),
                "sync_xmp": True,
            },
        )
        assert r_copy.status_code == 200
        data = r_copy.json()
        assert data["ok"] is True
        assert data["requested"] == 2
        assert data["copied"] == 2
        assert data["skipped"] == 0
        assert data["warnings"] == []
        assert data["sidecars_copied"] == 1
        assert data["can_undo"] is True

        dst_prot = target_dir / "IMG_0001.jpg"
        dst_prot_xmp = target_dir / "IMG_0001.jpg.xmp"
        dst_norm = target_dir / "IMG_0001 (1).jpg"
        assert dst_prot.is_file() and dst_prot.read_bytes() == prot_bytes
        assert dst_prot_xmp.is_file() and dst_prot_xmp.read_text(encoding="utf-8") == prot_xmp_text
        assert dst_norm.is_file() and dst_norm.read_bytes() == norm_bytes
        assert prot_img.is_file() and prot_img.read_bytes() == prot_bytes
        assert norm_img.is_file() and norm_img.read_bytes() == norm_bytes

        # POST /api/actions/undo deletes the copies while preserving originals
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        undo_data = r_undo.json()
        assert undo_data["ok"] is True
        assert undo_data["can_redo"] is True
        assert not dst_prot.exists()
        assert not dst_prot_xmp.exists()
        assert not dst_norm.exists()
        assert prot_img.is_file() and prot_img.read_bytes() == prot_bytes
        assert prot_xmp.is_file() and prot_xmp.read_text(encoding="utf-8") == prot_xmp_text
        assert norm_img.is_file() and norm_img.read_bytes() == norm_bytes

        # Partial copy (1 valid + 1 missing in-scope path) reports requested/copied/skipped/warnings
        missing_in_scope = normal_dir / "does_not_exist.jpg"
        r_partial = client.post(
            "/api/actions/copy-to-folder",
            json={
                "paths": [str(norm_img), str(missing_in_scope)],
                "target_dir": str(target_dir),
                "sync_xmp": False,
            },
        )
        assert r_partial.status_code == 200
        p_data = r_partial.json()
        assert p_data["ok"] is True
        assert p_data["requested"] == 2
        assert p_data["copied"] == 1
        assert p_data["skipped"] == 1
        assert len(p_data["warnings"]) == 1
        assert "Skipped missing file" in p_data["warnings"][0]

    def test_highlights_blur_floor_and_client_error_diagnostics(self, discovery_client, tmp_path):
        client, _ = discovery_client

        # 1. Even in a softer folder, shots below BLUR_ABSOLUTE_FLOOR (65.0) are excluded
        embs = np.eye(5, dtype=np.float32)
        candidates = [
            {"path": "blur_45.jpg", "quality_score": 95.0, "sharpness": 45.0, "mtime": 100.0},
            {"path": "blur_30.jpg", "quality_score": 94.0, "sharpness": 30.0, "mtime": 200.0},
            {"path": "sharp_1.jpg", "quality_score": 82.0, "sharpness": 120.0, "mtime": 300.0},
            {"path": "sharp_2.jpg", "quality_score": 80.0, "sharpness": 140.0, "mtime": 400.0},
            {"path": "sharp_3.jpg", "quality_score": 78.0, "sharpness": 160.0, "mtime": 500.0},
        ]
        picked = select_highlights_mmr(
            candidates,
            embs,
            count=3,
            diversity=0.5,
            exclude_blinks=False,
            exclude_blurry=True,
        )
        picked_paths = {p["path"] for p in picked}
        assert "blur_45.jpg" not in picked_paths
        assert "blur_30.jpg" not in picked_paths
        assert picked_paths == {"sharp_1.jpg", "sharp_2.jpg", "sharp_3.jpg"}

        # 2. Client error diagnostics endpoint records and surfaces in GET /api/diagnostics
        r_err = client.post(
            "/api/diagnostics/client-error",
            json={
                "kind": "error",
                "message": "TypeError: test diagnostic capture",
                "source": "app.js",
                "line": 123,
                "col": 4,
            },
        )
        assert r_err.status_code == 200
        assert r_err.json()["recorded"] is True

        r_diag = client.get("/api/diagnostics")
        assert r_diag.status_code == 200
        diag = r_diag.json()
        assert any(
            "test diagnostic capture" in str(item.get("message", ""))
            for item in diag.get("recent_client_errors", [])
        )

        # 3. Runtime verbose log-level toggle + API error capture + export bundle
        r_lvl_on = client.post("/api/diagnostics/log-level", json={"verbose": True})
        assert r_lvl_on.status_code == 200
        assert r_lvl_on.json()["verbose"] is True
        assert r_lvl_on.json()["level"] == "DEBUG"

        # Trigger a 400 API error so middleware records it into recent_api_issues
        r_bad = client.post("/api/actions/copy-to-folder", json={"paths": [], "target_dir": str(tmp_path)})
        assert r_bad.status_code == 400

        r_diag2 = client.get("/api/diagnostics")
        assert r_diag2.status_code == 200
        diag2 = r_diag2.json()
        assert diag2["verbose_logging"] is True
        assert any(
            item.get("path") == "/api/actions/copy-to-folder" and item.get("status") == 400
            for item in diag2.get("recent_api_issues", [])
        )

        r_exp = client.get("/api/diagnostics/export")
        assert r_exp.status_code == 200
        assert "GlassBoxPhoto_diagnostics.txt" in r_exp.headers.get("content-disposition", "")
        assert "Verbose Logging: ON (DEBUG)" in r_exp.text

        r_exp_post = client.post("/api/diagnostics/export")
        assert r_exp_post.status_code == 200
        exp_data = r_exp_post.json()
        assert exp_data["ok"] is True
        saved_diag = exp_data["path"]
        assert os.path.isfile(saved_diag)
        with open(saved_diag, "r", encoding="utf-8") as f:
            assert "Verbose Logging: ON (DEBUG)" in f.read()
        try:
            os.remove(saved_diag)
        except OSError:
            pass

        # Restore INFO level so test runner stays clean
        r_lvl_off = client.post("/api/diagnostics/log-level", json={"verbose": False})
        assert r_lvl_off.status_code == 200
        assert r_lvl_off.json()["level"] == "INFO"

