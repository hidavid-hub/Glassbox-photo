"""Comprehensive test suite for DupFinder Pro v8.7.0 Zero-Clutter Auto-Tagging & XMP Writer."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch

import numpy as np
from PIL import Image
import pytest
from fastapi.testclient import TestClient

import backend.catalog_bridge as catalog_mod
import backend.commands as commands_mod
import backend.lightroom_bridge as lr_mod
import config as config_mod
import web_api.server as server_mod
from backend.auto_tagger import _select_two_tier_tags, extract_deterministic_tags
from backend.commands import MoveFilesCommand, WriteXmpTagsCommand
from backend.face_culling import FACE_CACHE_ALGO
from backend.hashing_utils import get_hash_cache, hash_full_file
from backend.tag_bank import (
    CATEGORY_CAPS,
    TAG_BANK,
    VALID_CATEGORIES,
    format_hierarchical_tag,
    get_tag_label,
    tag_bank_hash,
)
from backend.xmp_writer import (
    merge_tags_into_xmp_bytes,
    parse_xmp_tags_from_bytes,
    read_xmp_tags,
    resolve_xmp_sidecar_path,
    write_xmp_tags_atomic,
)
from web_api.server import create_app


def _wait_scan(client: TestClient, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        resp = client.get("/api/scan/status")
        assert resp.status_code == 200
        data = resp.json()
        if not data["scanning"]:
            return data
        time.sleep(0.05)
    raise AssertionError("Scan did not complete within timeout")


def _file_fingerprint(path: Path) -> tuple[int, str, str]:
    raw = path.read_bytes()
    sha256 = hashlib.sha256(raw).hexdigest()
    _, xxh = hash_full_file(str(path), "xxHash", use_cache=False)
    assert xxh is not None
    return len(raw), xxh, sha256


def _build_darktable_db(db_path: Path, folder: str, filenames: list[str]) -> None:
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
        for idx, fname in enumerate(filenames, start=1):
            cur.execute(
                "INSERT INTO images (id, film_id, filename, flags, version) VALUES (?, 1, ?, 0, 0)",
                (idx, fname),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def isolated_autotag_client(tmp_path: Path, monkeypatch):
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
            "vault_dir": vault_dir,
            "catalog_actions_file": catalog_actions_file,
        }


class _DummyAppState:
    def __init__(self) -> None:
        self.processed_paths: set[str] = set()
        self.vault_view = None


class TestTagBankAndBudget:
    def test_tag_bank_size_uniqueness_categories_and_hash(self):
        assert len(TAG_BANK) >= 350
        slugs = [entry.slug for entry in TAG_BANK]
        assert len(slugs) == len(set(slugs)), "TAG_BANK must contain unique slugs"

        for entry in TAG_BANK:
            assert entry.category in CATEGORY_CAPS
            assert entry.category in VALID_CATEGORIES
            assert entry.slug == entry.slug.strip().lower()
            assert entry.en.strip() != ""
            assert entry.de.strip() != ""

        assert CATEGORY_CAPS == {"scene": 2, "subject": 2, "light": 1, "activity": 1}

        h1 = tag_bank_hash()
        h2 = tag_bank_hash()
        assert h1 == h2
        assert len(h1) == 64

        assert format_hierarchical_tag("scene", "mountain") == "dupfinder|ai|scene|mountain"
        assert format_hierarchical_tag("auto", "portrait", deterministic=True) == "dupfinder|auto|portrait"
        assert get_tag_label("mountain", "en") == "Mountain"
        assert get_tag_label("mountain", "de") == "Berg"

    def test_two_tier_category_caps_max_per_photo_and_zero_tag_fallback(self):
        # Assign high scores to 4 scenes, 4 subjects, 3 lights, 3 activities
        scores = np.zeros(len(TAG_BANK), dtype=np.float32)
        by_cat: dict[str, list[int]] = {c: [] for c in VALID_CATEGORIES}
        for idx, entry in enumerate(TAG_BANK):
            by_cat[entry.category].append(idx)

        for cat, indices in by_cat.items():
            for rank, idx in enumerate(indices[:4]):
                scores[idx] = 0.50 - (rank * 0.01)

        # High max_per_photo=10 still obeys CATEGORY_CAPS (scene<=2, subject<=2, light<=1, activity<=1) -> max 6
        auto_tags, suggested_tags = _select_two_tier_tags(
            scores,
            deterministic_slugs=[],
            existing_tags=[],
            auto_tag_threshold=0.26,
            auto_tag_suggest_threshold=0.22,
            max_per_photo=10,
            language="en",
            max_suggested=5,
        )
        cat_counts: dict[str, int] = {}
        for item in auto_tags:
            cat_counts[item["category"]] = cat_counts.get(item["category"], 0) + 1
        assert cat_counts == {"scene": 2, "subject": 2, "light": 1, "activity": 1}
        assert len(auto_tags) == 6
        assert len(suggested_tags) == 5

        # Respects auto_tag_max_per_photo=3
        auto_capped, _ = _select_two_tier_tags(
            scores,
            deterministic_slugs=[],
            existing_tags=[],
            auto_tag_threshold=0.26,
            auto_tag_suggest_threshold=0.22,
            max_per_photo=3,
            language="de",
        )
        assert len(auto_capped) == 3

        # Zero-Tag Fallback: when all scores < auto_tag_threshold -> 0 AI auto_tags!
        low_scores = np.full(len(TAG_BANK), 0.19, dtype=np.float32)
        low_scores[0] = 0.24  # between suggest_threshold (0.22) and auto_threshold (0.26)
        auto_zero, sugg_some = _select_two_tier_tags(
            low_scores,
            deterministic_slugs=[],
            existing_tags=[],
            auto_tag_threshold=0.26,
            auto_tag_suggest_threshold=0.22,
            max_per_photo=5,
        )
        assert auto_zero == []
        assert len(sugg_some) == 1
        assert sugg_some[0]["source"] == "ai"

        # All scores below suggest_threshold too -> both empty
        very_low = np.full(len(TAG_BANK), 0.10, dtype=np.float32)
        auto_empty, sugg_empty = _select_two_tier_tags(
            very_low,
            deterministic_slugs=[],
            existing_tags=[],
            auto_tag_threshold=0.26,
            auto_tag_suggest_threshold=0.22,
            max_per_photo=5,
        )
        assert auto_empty == []
        assert sugg_empty == []


class TestDeterministicTags:
    def test_face_cache_counts_map_to_portrait_couple_group(self, tmp_path: Path):
        cache = get_hash_cache()
        expected = [(1, "portrait"), (2, "couple"), (3, "group")]
        for count, expected_slug in expected:
            img_path = tmp_path / f"faces_{count}.jpg"
            # Colorful RGB image so it is not flagged as black-and-white
            Image.new("RGB", (64, 64), (20, 140, 220)).save(img_path, format="JPEG")
            st = os.stat(img_path)
            cache.set(
                str(img_path),
                int(st.st_size),
                int(st.st_mtime_ns),
                FACE_CACHE_ALGO,
                json.dumps({"face_count": count, "all_eyes_closed": False}),
            )
            slugs = extract_deterministic_tags(
                str(img_path),
                size=int(st.st_size),
                mtime_ns=int(st.st_mtime_ns),
                include_season=False,
            )
            assert expected_slug in slugs
            assert "black-and-white" not in slugs

    def test_exif_optics_grayscale_and_optional_season(self, tmp_path: Path):
        # 1. Wide-angle (16mm), long-exposure (2.5s), autumn (October)
        wide_path = tmp_path / "wide_long_autumn.jpg"
        img_color = Image.new("RGB", (64, 64), (220, 90, 30))
        exif1 = img_color.getexif()
        exif1[41989] = 16  # FocalLengthIn35mmFilm
        exif1[33434] = 2.5  # ExposureTime
        exif1[36867] = "2025:10:15 18:30:00"  # DateTimeOriginal (October -> autumn)
        img_color.save(wide_path, format="JPEG", exif=exif1.tobytes())

        slugs_no_season = extract_deterministic_tags(str(wide_path), include_season=False)
        assert "wide-angle" in slugs_no_season
        assert "long-exposure" in slugs_no_season
        assert "telephoto" not in slugs_no_season
        assert "autumn" not in slugs_no_season

        slugs_with_season = extract_deterministic_tags(str(wide_path), include_season=True)
        assert "wide-angle" in slugs_with_season
        assert "long-exposure" in slugs_with_season
        assert "autumn" in slugs_with_season

        # 2. Telephoto (135mm), grayscale image, winter (January)
        tele_bw_path = tmp_path / "tele_bw_winter.jpg"
        img_bw = Image.new("L", (64, 64), 128)
        exif2 = img_bw.getexif()
        exif2[41989] = 135
        exif2[36867] = "2026:01:20 09:00:00"
        img_bw.save(tele_bw_path, format="JPEG", exif=exif2.tobytes())

        slugs_bw = extract_deterministic_tags(str(tele_bw_path), include_season=True)
        assert "telephoto" in slugs_bw
        assert "black-and-white" in slugs_bw
        assert "winter" in slugs_bw

        # 3. Spring (April) & Summer (July)
        for month, expected_season in (("04", "spring"), ("07", "summer")):
            p = tmp_path / f"season_{expected_season}.jpg"
            im = Image.new("RGB", (64, 64), (40, 180, 90))
            ex = im.getexif()
            ex[36867] = f"2025:{month}:10 12:00:00"
            im.save(p, format="JPEG", exif=ex.tobytes())
            assert expected_season in extract_deterministic_tags(str(p), include_season=True)


class TestXmpWriterAndReader:
    def test_create_filename_and_stem_sidecars_and_preserve_jpg_byte_identity(self, tmp_path: Path):
        jpg_filename = tmp_path / "alpine_shot.jpg"
        jpg_stem = tmp_path / "beach_shot.jpg"
        Image.new("RGB", (80, 60), (50, 120, 210)).save(jpg_filename, format="JPEG", quality=92)
        Image.new("RGB", (80, 60), (210, 180, 90)).save(jpg_stem, format="JPEG", quality=92)

        fp_before_1 = _file_fingerprint(jpg_filename)
        fp_before_2 = _file_fingerprint(jpg_stem)

        # Filename schema -> alpine_shot.jpg.xmp
        res1 = write_xmp_tags_atomic(
            str(jpg_filename),
            ["dupfinder|ai|scene|mountain", "dupfinder|auto|wide-angle"],
            naming="filename",
        )
        expected_xmp_1 = Path(resolve_xmp_sidecar_path(str(jpg_filename), naming="filename"))
        assert expected_xmp_1 == tmp_path / "alpine_shot.jpg.xmp"
        assert res1["xmp_path"] == str(expected_xmp_1)
        assert res1["created"] is True
        assert expected_xmp_1.is_file()

        xmp_text_1 = expected_xmp_1.read_text(encoding="utf-8")
        assert "dc:subject" in xmp_text_1
        assert "lr:hierarchicalSubject" in xmp_text_1
        assert "mountain" in xmp_text_1
        assert "dupfinder|ai|scene|mountain" in xmp_text_1

        # Stem schema -> beach_shot.xmp
        res2 = write_xmp_tags_atomic(
            str(jpg_stem),
            ["dupfinder|ai|scene|beach"],
            naming="stem",
        )
        expected_xmp_2 = Path(resolve_xmp_sidecar_path(str(jpg_stem), naming="stem"))
        assert expected_xmp_2 == tmp_path / "beach_shot.xmp"
        assert res2["xmp_path"] == str(expected_xmp_2)
        assert expected_xmp_2.is_file()

        # Byte-identity of original JPGs (size, xxHash, SHA-256)
        assert _file_fingerprint(jpg_filename) == fp_before_1
        assert _file_fingerprint(jpg_stem) == fp_before_2

        # Reader returns written tags
        assert read_xmp_tags(str(jpg_filename), use_cache=False, preferred_naming="filename") == [
            "dupfinder|ai|scene|mountain",
            "dupfinder|auto|wide-angle",
        ]
        assert read_xmp_tags(str(jpg_stem), use_cache=False, preferred_naming="stem") == [
            "dupfinder|ai|scene|beach",
        ]

    def test_nondestructive_merge_preserves_darktable_and_crs_namespaces_no_duplicates(
        self, tmp_path: Path
    ):
        existing_xmp = (
            '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">\n'
            ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
            '  <rdf:Description rdf:about=""\n'
            '    xmlns:xmp="http://ns.adobe.com/xap/1.0/"\n'
            '    xmlns:darktable="http://darktable.sf.net/"\n'
            '    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"\n'
            '    xmlns:dc="http://purl.org/dc/elements/1.1/"\n'
            '    xmlns:lr="http://ns.adobe.com/lightroom/1.0/"\n'
            '    xmp:Rating="4"\n'
            '    crs:Exposure2012="+0.50"\n'
            '    darktable:xmp_version="5">\n'
            '   <darktable:history>\n'
            '    <rdf:Seq>\n'
            '     <rdf:li darktable:num="0" darktable:operation="colorin" darktable:enabled="1"/>\n'
            '    </rdf:Seq>\n'
            '   </darktable:history>\n'
            '   <dc:subject>\n'
            '    <rdf:Bag>\n'
            '     <rdf:li>existing_tag</rdf:li>\n'
            '     <rdf:li>mountain</rdf:li>\n'
            '    </rdf:Bag>\n'
            '   </dc:subject>\n'
            '   <lr:hierarchicalSubject>\n'
            '    <rdf:Bag>\n'
            '     <rdf:li>dupfinder|ai|scene|mountain</rdf:li>\n'
            '    </rdf:Bag>\n'
            '   </lr:hierarchicalSubject>\n'
            '  </rdf:Description>\n'
            ' </rdf:RDF>\n'
            '</x:xmpmeta>\n'
            '<?xpacket end="w"?>\n'
        ).encode("utf-8")

        merged = merge_tags_into_xmp_bytes(
            existing_xmp,
            ["dupfinder|ai|scene|mountain", "dupfinder|ai|light|sunset"],
        )
        merged_text = merged.decode("utf-8")

        # Existing namespaces & nodes preserved without ns0: mangling
        assert "ns0:" not in merged_text
        assert "xmlns:darktable=" in merged_text
        assert "xmlns:crs=" in merged_text
        assert 'xmp:Rating="4"' in merged_text
        assert 'crs:Exposure2012="+0.50"' in merged_text
        assert 'darktable:operation="colorin"' in merged_text
        assert "existing_tag" in merged_text

        # No duplicate tags created
        assert merged_text.count(">dupfinder|ai|scene|mountain<") == 1
        assert merged_text.count(">mountain<") == 1
        assert merged_text.count(">dupfinder|ai|light|sunset<") == 1
        assert merged_text.count(">sunset<") == 1

        parsed = parse_xmp_tags_from_bytes(merged)
        assert "dupfinder|ai|scene|mountain" in parsed
        assert "dupfinder|ai|light|sunset" in parsed
        assert "existing_tag" in parsed

    @pytest.mark.parametrize(
        "malicious_xml",
        [
            b'<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><x:xmpmeta>&xxe;</x:xmpmeta>',
            b'<?xml version="1.0"?><!ENTITY lol "lol"><x:xmpmeta/>',
        ],
    )
    def test_xxe_declarations_rejected_with_value_error(self, malicious_xml: bytes):
        with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
            merge_tags_into_xmp_bytes(malicious_xml, ["dupfinder|ai|scene|mountain"])

        with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
            parse_xmp_tags_from_bytes(malicious_xml)


class TestWriteXmpTagsCommandAndDuplicateSync:
    def test_write_xmp_tags_command_undo_redo_new_and_existing_sidecars(self, tmp_path: Path):
        # 1. Newly created .xmp -> undo deletes, redo recreates
        img_new = tmp_path / "new_photo.jpg"
        Image.new("RGB", (64, 64), (10, 100, 180)).save(img_new, format="JPEG")
        xmp_new = tmp_path / "new_photo.jpg.xmp"

        cmd_new = WriteXmpTagsCommand(
            {str(img_new): ["dupfinder|ai|scene|forest"]},
            naming="filename",
        )
        assert cmd_new.execute() is True
        assert cmd_new.files_written == 1
        assert cmd_new.tags_written == 1
        assert xmp_new.is_file()
        assert "dupfinder|ai|scene|forest" in read_xmp_tags(str(img_new), use_cache=False)

        assert cmd_new.undo() is True
        assert not xmp_new.exists()

        assert cmd_new.redo() is True
        assert xmp_new.is_file()
        assert "dupfinder|ai|scene|forest" in read_xmp_tags(str(img_new), use_cache=False)

        # 2. Pre-existing .xmp -> undo restores exact original bytes, redo merges again
        img_exist = tmp_path / "existing_photo.jpg"
        Image.new("RGB", (64, 64), (180, 100, 10)).save(img_exist, format="JPEG")
        xmp_exist = tmp_path / "existing_photo.jpg.xmp"
        original_bytes = (
            '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
            ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
            '  <rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="5"/>\n'
            ' </rdf:RDF>\n'
            '</x:xmpmeta>\n'
            '<?xpacket end="w"?>\n'
        ).encode("utf-8")
        xmp_exist.write_bytes(original_bytes)

        cmd_exist = WriteXmpTagsCommand(
            {str(img_exist): ["dupfinder|ai|scene|lake"]},
            naming="filename",
        )
        assert cmd_exist.execute() is True
        assert xmp_exist.read_bytes() != original_bytes
        assert "dupfinder|ai|scene|lake" in read_xmp_tags(str(img_exist), use_cache=False)

        assert cmd_exist.undo() is True
        assert xmp_exist.read_bytes() == original_bytes

        assert cmd_exist.redo() is True
        assert "dupfinder|ai|scene|lake" in read_xmp_tags(str(img_exist), use_cache=False)

    def test_duplicate_sync_vault_and_trash_moves_and_restores_jpg_xmp(
        self, tmp_path: Path, monkeypatch
    ):
        vault_dir = tmp_path / "sync_vault"
        vault_meta = vault_dir / "metadata.json"
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))

        # 1. Vault move + Undo with sync_xmp=True for loose .jpg + auto-tagged .jpg.xmp
        dup_jpg = tmp_path / "dup_vacation.jpg"
        Image.new("RGB", (64, 64), (30, 150, 200)).save(dup_jpg, format="JPEG")
        write_xmp_tags_atomic(str(dup_jpg), ["dupfinder|ai|scene|mountain"], naming="filename")
        dup_xmp = tmp_path / "dup_vacation.jpg.xmp"
        assert dup_xmp.is_file()
        xmp_bytes_before = dup_xmp.read_bytes()

        state = _DummyAppState()
        cmd_vault = MoveFilesCommand(
            app_state=state,
            file_paths={str(dup_jpg)},
            mode="vault",
            sync_xmp=True,
        )
        assert cmd_vault.execute() is True
        assert not dup_jpg.exists()
        assert not dup_xmp.exists()
        vault_files = list(vault_dir.iterdir())
        assert any(f.name.endswith("dup_vacation.jpg") for f in vault_files)
        assert any(f.name.endswith("dup_vacation.jpg.xmp") for f in vault_files)

        assert cmd_vault.undo() is True
        assert dup_jpg.is_file()
        assert dup_xmp.is_file()
        assert dup_xmp.read_bytes() == xmp_bytes_before

        # 2. Trash delete with sync_xmp=True sends BOTH .jpg and .jpg.xmp to send2trash
        trashed_paths: list[str] = []
        with patch("backend.commands.send2trash", side_effect=lambda p: trashed_paths.append(p)):
            cmd_trash = MoveFilesCommand(
                app_state=state,
                file_paths={str(dup_jpg)},
                mode="trash",
                sync_xmp=True,
            )
            assert cmd_trash.execute() is True

        norm_trashed = {os.path.normcase(os.path.normpath(p)) for p in trashed_paths}
        assert os.path.normcase(os.path.normpath(str(dup_jpg))) in norm_trashed
        assert os.path.normcase(os.path.normpath(str(dup_xmp))) in norm_trashed


class TestWebApiAutoTaggingEndToEnd:
    def test_scan_reads_existing_xmp_tags_and_results_query_filters_by_tag(
        self, isolated_autotag_client, tmp_path: Path
    ):
        client, _ = isolated_autotag_client
        scan_dir = tmp_path / "xmp_scan_dir"
        scan_dir.mkdir()

        img1 = scan_dir / "alp_orig.jpg"
        img2 = scan_dir / "alp_copy.jpg"
        Image.new("RGB", (64, 64), (70, 140, 210)).save(img1, format="JPEG")
        img2.write_bytes(img1.read_bytes())

        write_xmp_tags_atomic(
            str(img1),
            ["dupfinder|ai|scene|mountain", "dupfinder|ai|light|golden-hour"],
            naming="filename",
        )

        r_start = client.post(
            "/api/scan/start",
            json={"folders": [str(scan_dir)], "mode": "exact"},
        )
        assert r_start.status_code == 200
        _wait_scan(client)

        r_all = client.get("/api/results")
        assert r_all.status_code == 200
        data_all = r_all.json()
        assert data_all["total_sets"] == 1
        metas_by_name = {m["name"]: m for m in data_all["sets"][0]["metas"]}
        assert "dupfinder|ai|scene|mountain" in metas_by_name["alp_orig.jpg"]["xmp_tags"]

        # Query filter by XMP tag leaf ("mountain") finds the set
        r_hit = client.get("/api/results", params={"q": "mountain"})
        assert r_hit.status_code == 200
        assert r_hit.json()["total_sets"] == 1

        # Non-matching query returns 0 sets
        r_miss = client.get("/api/results", params={"q": "nonexistent_tag_xyz"})
        assert r_miss.status_code == 200
        assert r_miss.json()["total_sets"] == 0

    def test_mixed_batch_routing_catalog_bridge_vs_xmp_sidecar_and_byte_identity(
        self, isolated_autotag_client, tmp_path: Path
    ):
        client, paths = isolated_autotag_client
        photo_dir = tmp_path / "mixed_photos"
        photo_dir.mkdir()

        cataloged_jpg = photo_dir / "dt_cataloged.jpg"
        loose_jpg = photo_dir / "loose_photo.jpg"
        Image.new("RGB", (64, 64), (20, 160, 80)).save(cataloged_jpg, format="JPEG")
        Image.new("RGB", (64, 64), (160, 40, 120)).save(loose_jpg, format="JPEG")

        fp_cat_before = _file_fingerprint(cataloged_jpg)
        fp_loose_before = _file_fingerprint(loose_jpg)

        # Build and connect synthetic darktable catalog containing ONLY cataloged_jpg
        dt_db = tmp_path / "library.db"
        _build_darktable_db(dt_db, str(photo_dir), ["dt_cataloged.jpg"])
        r_conn = client.post(
            "/api/catalog/connect",
            json={"provider": "darktable", "catalog_path": str(dt_db)},
        )
        assert r_conn.status_code == 200
        assert r_conn.json()["connected"] is True

        # Allow scope
        client.app.state.ctx.folders = [str(photo_dir)]

        # Apply mixed batch via POST /api/autotag/apply
        r_apply = client.post(
            "/api/autotag/apply",
            json={
                "items": {
                    str(cataloged_jpg): ["dupfinder|ai|scene|forest"],
                    str(loose_jpg): ["dupfinder|ai|scene|beach", "dupfinder|auto|portrait"],
                },
                "xmp_sidecar_naming": "filename",
            },
        )
        assert r_apply.status_code == 200
        body = r_apply.json()
        assert body["ok"] is True
        assert body["bridge_provider"] == "darktable"
        assert body["bridge_files"] == 1
        assert body["bridge_tags"] == 1
        assert body["xmp_files"] == 1
        assert body["xmp_tags"] == 2
        assert body["can_undo"] is True

        # Cataloged file MUST NOT have an .xmp written by DupFinder Pro; it MUST be in catalog_actions.json
        assert not (photo_dir / "dt_cataloged.jpg.xmp").exists()
        assert not (photo_dir / "dt_cataloged.xmp").exists()
        actions_file = paths["catalog_actions_file"]
        assert actions_file.is_file()
        actions_data = json.loads(actions_file.read_text(encoding="utf-8"))
        assert actions_data["provider"] == "darktable"
        assert actions_data["tags"] == [
            {
                "tag": "dupfinder|ai|scene|forest",
                "paths": [os.path.normpath(str(cataloged_jpg))],
            }
        ]

        # Loose file MUST have .jpg.xmp written and original bytes 100% unchanged
        loose_xmp = photo_dir / "loose_photo.jpg.xmp"
        assert loose_xmp.is_file()
        assert read_xmp_tags(str(loose_jpg), use_cache=False, preferred_naming="filename") == [
            "dupfinder|ai|scene|beach",
            "dupfinder|auto|portrait",
        ]
        assert _file_fingerprint(cataloged_jpg) == fp_cat_before
        assert _file_fingerprint(loose_jpg) == fp_loose_before

        # Undo via API removes the newly created loose .jpg.xmp
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert not loose_xmp.exists()


class TestLuaPluginsV870Smoke:
    def test_darktable_and_lightroom_lua_plugins_v870_hierarchical_tags(self):
        from config import APP_VERSION

        repo_root = Path(__file__).resolve().parent.parent

        dt_lua = (repo_root / "darktable_plugin" / "dupfinder_bridge.lua").read_text(encoding="utf-8")
        assert f"Version: {APP_VERSION}" in dt_lua
        # Avoids double-prefixing when tag already contains "|" ("dupfinder|..." or "GlassBox|...")
        assert 'not full_tag:find("|", 1, true)' in dt_lua
        assert '"GlassBox|" .. full_tag' in dt_lua

        lr_lua = (
            repo_root / "lightroom_plugin" / "DupFinderPro.lrplugin" / "ImportRejects.lua"
        ).read_text(encoding="utf-8")
        assert f"v{APP_VERSION}" in lr_lua
        # Splits hierarchical "|" tags and sets includeOnExport = (idx == #parts) (false on root/parents)
        assert 'item.tag:gmatch("[^|]+")' in lr_lua
        assert "local includeOnExport = (idx == #parts)" in lr_lua
        assert "catalog:createKeyword(part, {}, includeOnExport, parent, true)" in lr_lua
