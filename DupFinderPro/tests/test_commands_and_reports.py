import json
import os
import shutil
from unittest.mock import patch

import backend.commands as commands_mod
from backend.commands import (
    ConsolidateBestCommand,
    MoveFilesCommand,
    RenameFileCommand,
    ReplaceWithHardlinkCommand,
    find_xmp_sidecars,
    validate_safe_filename,
)
from backend.scanner import is_companion_pair_set
from web_api.server import WebStateManager as StateManager
from utils.report_generator import _create_thumbnail, generate_enhanced_html_report


class TestMoveFilesCommand:
    def test_quarantine_move_collision_free_and_undo(self, tmp_path):
        dir_a = tmp_path / "a"
        dir_b = tmp_path / "b"
        quarantine = tmp_path / "quarantine"
        dir_a.mkdir()
        dir_b.mkdir()

        # Two files with the exact same basename in different folders
        file_a = dir_a / "report.txt"
        file_b = dir_b / "report.txt"
        file_a.write_text("alpha", encoding="utf-8")
        file_b.write_text("beta", encoding="utf-8")

        state = StateManager()
        state.selection = {str(file_a), str(file_b)}
        callback_events = []

        cmd = MoveFilesCommand(
            app_state=state,
            file_paths={str(file_a), str(file_b)},
            mode="quarantine",
            quarantine_path=str(quarantine),
            on_complete=lambda action, mapping: callback_events.append((action, mapping)),
        )

        assert cmd.execute() is True
        assert not file_a.exists()
        assert not file_b.exists()

        moved_files = list(quarantine.iterdir())
        assert len(moved_files) == 2
        assert len({p.name for p in moved_files}) == 2
        assert {str(file_a), str(file_b)}.issubset(state.processed_paths)
        assert state.selection == set()
        assert callback_events[-1][0] == "execute"
        assert len(callback_events[-1][1]) == 2

        # Undo restores both files with original contents
        assert cmd.undo() is True
        assert file_a.read_text(encoding="utf-8") == "alpha"
        assert file_b.read_text(encoding="utf-8") == "beta"
        assert str(file_a) not in state.processed_paths
        assert str(file_b) not in state.processed_paths
        assert list(quarantine.iterdir()) == []
        assert callback_events[-1][0] == "undo"

    def test_quarantine_requires_quarantine_path(self, tmp_path):
        f = tmp_path / "x.txt"
        f.write_text("data", encoding="utf-8")
        state = StateManager()

        cmd = MoveFilesCommand(state, {str(f)}, mode="quarantine", quarantine_path=None)
        assert cmd.execute() is False
        assert f.exists()

    def test_vault_move_and_undo_without_vault_view(self, tmp_path, monkeypatch):
        vault_dir = tmp_path / "vault"
        vault_meta = vault_dir / "metadata.json"
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))

        src = tmp_path / "photo.png"
        src.write_bytes(b"fake-png-bytes")

        state = StateManager()
        # Explicitly verify no vault_view object is required
        assert getattr(state, "vault_view", None) is None

        cmd = MoveFilesCommand(state, {str(src)}, mode="vault", vault_view=None)
        assert cmd.execute() is True
        assert not src.exists()
        assert vault_meta.exists()

        metadata = json.loads(vault_meta.read_text(encoding="utf-8"))
        assert len(metadata) == 1
        vaulted_name = next(iter(metadata.keys()))
        assert metadata[vaulted_name]["original_path"] == str(src)
        assert (vault_dir / vaulted_name).exists()

        assert cmd.undo() is True
        assert src.read_bytes() == b"fake-png-bytes"
        metadata_after = json.loads(vault_meta.read_text(encoding="utf-8"))
        assert metadata_after == {}
        assert not (vault_dir / vaulted_name).exists()

    def test_trash_mode_and_undo_handling(self, tmp_path):
        src = tmp_path / "trash_me.txt"
        src.write_text("bye", encoding="utf-8")
        state = StateManager()

        with patch("backend.commands.send2trash") as mock_trash:
            cmd = MoveFilesCommand(state, {str(src)}, mode="trash")
            assert cmd.execute() is True
            mock_trash.assert_called_once_with(str(src))
            assert str(src) in state.processed_paths

            # Trash undo should not raise
            assert cmd.undo() is True


class TestReportGenerator:
    def test_create_thumbnail_valid_and_invalid(self, synthetic_images_dir, tmp_path):
        thumb = _create_thumbnail(str(synthetic_images_dir["png_high"]))
        assert thumb is not None
        assert thumb.startswith("data:image/png;base64,")

        assert _create_thumbnail(str(synthetic_images_dir["corrupt_jpg"])) is None
        assert _create_thumbnail(str(tmp_path / "nonexistent.png")) is None

    def test_generate_enhanced_html_report(self, synthetic_images_dir, tmp_path):
        report_path = tmp_path / "report.html"
        duplicates = [
            {
                "size": os.path.getsize(synthetic_images_dir["png_high"]),
                "metas": [
                    {"path": str(synthetic_images_dir["png_high"]), "size": 1024},
                    {"path": str(synthetic_images_dir["png_exact_copy"]), "size": 1024},
                    {"path": str(synthetic_images_dir["corrupt_jpg"]), "size": 100},
                ],
                "similarity_scores": [100.0, 100.0, 92.5],
            }
        ]
        scan_path = 'C:\\scans\\<script>alert("xss")</script>'

        generate_enhanced_html_report(str(report_path), duplicates, 2048, scan_path)

        assert report_path.exists()
        content = report_path.read_text(encoding="utf-8")
        assert "<!DOCTYPE html>" in content
        assert "Duplicate File Report" in content
        # Scan path must be HTML-escaped
        assert "<script>alert" not in content
        assert "&lt;script&gt;alert" in content
        assert "Similarity: 92.5%" in content
        assert "data:image/png;base64," in content


class TestConsolidateBestCommand:
    def test_consolidate_copy_best_collision_free_and_undo(self, tmp_path):
        from datetime import datetime

        dir_a = tmp_path / "src_a"
        dir_b = tmp_path / "src_b"
        target_dir = tmp_path / "consolidated"
        dir_a.mkdir()
        dir_b.mkdir()

        # Two best files with identical basename in different folders
        file_a = dir_a / "photo.jpg"
        file_b = dir_b / "photo.jpg"
        file_a.write_bytes(b"image-alpha-bytes")
        file_b.write_bytes(b"image-beta-bytes")

        fixed_ts = datetime(2025, 7, 15, 12, 0, 0).timestamp()
        os.utime(file_a, (fixed_ts, fixed_ts))
        os.utime(file_b, (fixed_ts, fixed_ts))

        state = StateManager()
        plan = [
            {"best_path": str(file_a), "best_protected": False, "dupe_paths": []},
            {"best_path": str(file_b), "best_protected": False, "dupe_paths": []},
        ]
        cmd = ConsolidateBestCommand(
            app_state=state,
            plan=plan,
            target_dir=str(target_dir),
            action="copy_best",
            organize_by_date=True,
        )

        assert cmd.execute() is True
        assert cmd.consolidated_count == 2
        assert cmd.vaulted_count == 0
        # Originals remain intact
        assert file_a.read_bytes() == b"image-alpha-bytes"
        assert file_b.read_bytes() == b"image-beta-bytes"

        date_subdir = target_dir / "2025" / "2025-07"
        assert date_subdir.is_dir()
        copied = sorted(date_subdir.iterdir())
        assert len(copied) == 2
        assert len({p.name for p in copied}) == 2
        assert {p.read_bytes() for p in copied} == {b"image-alpha-bytes", b"image-beta-bytes"}

        # Undo removes the created copies and cleans up empty date subdirectories
        assert cmd.undo() is True
        assert not date_subdir.exists()
        assert file_a.read_bytes() == b"image-alpha-bytes"
        assert file_b.read_bytes() == b"image-beta-bytes"


class TestCommandProgressCallbacks:
    def test_move_files_command_progress_cb(self, tmp_path):
        quarantine = tmp_path / "quarantine_prog"
        files = []
        for idx in range(3):
            f = tmp_path / f"item_{idx}.txt"
            f.write_text(f"payload-{idx}", encoding="utf-8")
            files.append(str(f))

        state = StateManager()
        events: list[tuple[int, int, str]] = []

        cmd = MoveFilesCommand(
            app_state=state,
            file_paths=set(files),
            mode="quarantine",
            quarantine_path=str(quarantine),
            progress_cb=lambda done, total, name: events.append((done, total, name)),
        )
        assert cmd.execute() is True
        assert len(events) >= 1
        assert events[0][0] == 1
        assert events[-1][0] == events[-1][1] == 3
        assert isinstance(events[-1][2], str) and len(events[-1][2]) > 0

    def test_replace_with_hardlink_command_progress_cb(self, tmp_path, monkeypatch):
        real_os_link = os.link

        def _safe_link(src, dst):
            try:
                real_os_link(src, dst)
            except PermissionError:
                shutil.copy2(src, dst)

        monkeypatch.setattr(os, "link", _safe_link)

        payload = b"hardlink progress callback bytes " * 40
        keep = tmp_path / "keep.bin"
        dup1 = tmp_path / "dup1.bin"
        dup2 = tmp_path / "dup2.bin"
        for f in (keep, dup1, dup2):
            f.write_bytes(payload)

        state = StateManager()
        events: list[tuple[int, int, str]] = []

        cmd = ReplaceWithHardlinkCommand(
            app_state=state,
            replacements={str(dup1): str(keep), str(dup2): str(keep)},
            progress_cb=lambda done, total, name: events.append((done, total, name)),
        )
        assert cmd.execute() is True
        assert len(events) >= 1
        assert events[0][0] == 1
        assert events[-1][0] == events[-1][1] == 2
        assert events[-1][2] in {"dup1.bin", "dup2.bin"}

    def test_consolidate_best_command_progress_cb(self, tmp_path, monkeypatch):
        vault_dir = tmp_path / "vault_prog"
        vault_meta = vault_dir / "metadata.json"
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))

        src_dir = tmp_path / "src_prog"
        target_dir = tmp_path / "target_prog"
        src_dir.mkdir()

        best_file = src_dir / "best.bin"
        dup_a = src_dir / "dup_a.bin"
        dup_b = src_dir / "dup_b.bin"
        for f in (best_file, dup_a, dup_b):
            f.write_bytes(b"consolidate-prog-bytes")

        state = StateManager()
        events: list[tuple[int, int, str]] = []
        plan = [
            {
                "best_path": str(best_file),
                "best_protected": False,
                "dupe_paths": [str(dup_a), str(dup_b)],
            }
        ]

        cmd = ConsolidateBestCommand(
            app_state=state,
            plan=plan,
            target_dir=str(target_dir),
            action="move_best_vault_dupes",
            organize_by_date=False,
            progress_cb=lambda done, total, name: events.append((done, total, name)),
        )
        assert cmd.execute() is True
        assert len(events) >= 1
        assert events[0][0] == 1
        assert events[-1][0] == events[-1][1] == 3
        assert isinstance(events[-1][2], str) and len(events[-1][2]) > 0


class TestRenameFileCommand:
    def test_rename_normal_preserve_ext_collision_case_only_and_undo(self, tmp_path):
        import pytest

        # 1. Normal rename + undo + selection & callback updates
        f1 = tmp_path / "a.jpg"
        f1.write_bytes(b"jpeg-alpha")
        state = StateManager()
        state.selection = {str(f1)}
        cb_events: list[tuple[str, str, str]] = []

        cmd1 = RenameFileCommand(
            app_state=state,
            old_path=str(f1),
            new_name="renamed.jpg",
            on_complete=lambda act, src, dst: cb_events.append((act, src, dst)),
        )
        assert cmd1.execute() is True
        renamed_path = tmp_path / "renamed.jpg"
        assert not f1.exists()
        assert renamed_path.read_bytes() == b"jpeg-alpha"
        assert state.selection == {str(renamed_path)}
        assert cb_events[-1] == ("execute", str(f1), str(renamed_path))

        assert cmd1.undo() is True
        assert f1.read_bytes() == b"jpeg-alpha"
        assert not renamed_path.exists()
        assert state.selection == {str(f1)}
        assert cb_events[-1] == ("undo", str(renamed_path), str(f1))

        # 2. Automatic preservation of original extension when omitted
        cmd2 = RenameFileCommand(app_state=state, old_path=str(f1), new_name="vacation_shot")
        assert cmd2.execute() is True
        ext_preserved = tmp_path / "vacation_shot.jpg"
        assert ext_preserved.read_bytes() == b"jpeg-alpha"
        assert cmd2.undo() is True
        assert f1.exists()

        # 3. Collision protection (-1 suffix when target already exists)
        existing = tmp_path / "taken.jpg"
        existing.write_bytes(b"already-here")
        cmd3 = RenameFileCommand(app_state=state, old_path=str(f1), new_name="taken.jpg")
        assert cmd3.execute() is True
        collided = tmp_path / "taken-1.jpg"
        assert collided.read_bytes() == b"jpeg-alpha"
        assert existing.read_bytes() == b"already-here"
        assert cmd3.undo() is True
        assert f1.read_bytes() == b"jpeg-alpha"
        assert not collided.exists()

        # 4. Case-only rename on Windows (photo.jpg -> PHOTO.jpg -> undo -> photo.jpg)
        case_dir = tmp_path / "case_dir"
        case_dir.mkdir()
        case_file = case_dir / "photo.jpg"
        case_file.write_bytes(b"case-bytes")
        cmd_case = RenameFileCommand(app_state=state, old_path=str(case_file), new_name="PHOTO.jpg")
        assert cmd_case.execute() is True
        assert os.listdir(case_dir) == ["PHOTO.jpg"]
        assert (case_dir / "PHOTO.jpg").read_bytes() == b"case-bytes"

        assert cmd_case.undo() is True
        assert os.listdir(case_dir) == ["photo.jpg"]
        assert (case_dir / "photo.jpg").read_bytes() == b"case-bytes"

        # Invalid empty old_path raises ValueError
        with pytest.raises(ValueError):
            RenameFileCommand(app_state=state, old_path="   ", new_name="ok.jpg")

    def test_validate_safe_filename_rejects_invalid_inputs(self, tmp_path):
        import pytest

        f = tmp_path / "source.jpg"
        f.write_bytes(b"safe")
        state = StateManager()

        invalid_names = [
            "",
            "   ",
            ".",
            "..",
            "../evil.jpg",
            "..\\evil.jpg",
            "sub/file.jpg",
            "sub\\file.jpg",
            "CON.jpg",
            "con",
            "NUL.txt",
            "COM1.png",
            "LPT9.doc",
            "PRN.tar.gz",
            "bad?name.jpg",
            "a:b.jpg",
            "star*name.jpg",
            "<tag>.jpg",
            "pipe|name.jpg",
            'quote"name.jpg',
            "trailing.",
            "null\x00byte.jpg",
            "ctrl\x07char.jpg",
            "x" * 205 + ".jpg",
        ]
        for bad in invalid_names:
            with pytest.raises(ValueError):
                validate_safe_filename(bad)
            with pytest.raises(ValueError):
                RenameFileCommand(app_state=state, old_path=str(f), new_name=bad)
        assert f.exists()


class TestCompanionPairProtection:
    def test_positive_raw_jpeg_and_live_photo_pairs(self):
        # RAW + JPEG in same directory & same stem
        assert is_companion_pair_set(
            [r"C:\Photos\Trip\DSC01234.ARW", r"C:\Photos\Trip\DSC01234.JPG"]
        ) is True
        assert is_companion_pair_set(
            [r"C:\Photos\Trip\IMG_1.CR3", r"C:\Photos\Trip\IMG_1.jpeg"]
        ) is True
        assert is_companion_pair_set(
            [r"C:\Photos\Trip\DSC_1.NEF", r"C:\Photos\Trip\dsc_1.jpg"]
        ) is True
        # Apple Live Photo (HEIC + MOV)
        assert is_companion_pair_set(
            [r"C:\Photos\iPhone\IMG_0001.HEIC", r"C:\Photos\iPhone\IMG_0001.MOV"]
        ) is True

    def test_negative_cases_not_companion_pairs(self):
        # Different directories
        assert is_companion_pair_set(
            [r"C:\Photos\A\DSC01234.ARW", r"C:\Photos\B\DSC01234.JPG"]
        ) is False
        # Different stems
        assert is_companion_pair_set(
            [r"C:\Photos\Trip\DSC01234.ARW", r"C:\Photos\Trip\DSC01235.JPG"]
        ) is False
        # Two JPEGs without RAW or MOV
        assert is_companion_pair_set(
            [r"C:\Photos\Trip\IMG_1.jpg", r"C:\Photos\Trip\IMG_1.jpeg"]
        ) is False
        # Extra 3rd file with another format
        assert is_companion_pair_set(
            [
                r"C:\Photos\Trip\DSC01234.ARW",
                r"C:\Photos\Trip\DSC01234.JPG",
                r"C:\Photos\Trip\DSC01234.PNG",
            ]
        ) is False
        # Single file or empty list
        assert is_companion_pair_set([r"C:\Photos\Trip\DSC01234.ARW"]) is False
        assert is_companion_pair_set([]) is False

    def test_filter_companion_pairs_in_multi_shot_burst_and_heif(self):
        from backend.scanner import filter_companion_pairs_in_set

        # Multi-shot burst with RAW+JPEG pairs collapses to just the RAWs
        metas = [
            {"path": r"C:\Photos\Trip\_DSC1577.ARW", "size": 30_000_000},
            {"path": r"C:\Photos\Trip\_DSC1577.JPG", "size": 5_000_000},
            {"path": r"C:\Photos\Trip\_DSC1578.ARW", "size": 31_000_000},
            {"path": r"C:\Photos\Trip\_DSC1578.JPG", "size": 5_100_000},
        ]
        kept, scores = filter_companion_pairs_in_set(metas, [100.0, 99.5, 96.0, 95.5])
        assert [m["path"] for m in kept] == [
            r"C:\Photos\Trip\_DSC1577.ARW",
            r"C:\Photos\Trip\_DSC1578.ARW",
        ]
        assert scores == [100.0, 96.0]

        # RAW + HEIF pure pair collapses to 1 item (so set is dropped)
        kept_heif, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.CR3", "size": 25_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000.HIF", "size": 4_000_000},
            ]
        )
        assert [m["path"] for m in kept_heif] == [r"C:\Photos\Trip\IMG_1000.CR3"]

        # Live-Photo HEIC + MOV inside a larger set hides only the companion .MOV
        kept_live, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\iPhone\IMG_0001.HEIC", "size": 3_000_000},
                {"path": r"C:\Photos\iPhone\IMG_0001.MOV", "size": 6_000_000},
                {"path": r"C:\Photos\iPhone\IMG_0002.HEIC", "size": 3_100_000},
            ]
        )
        assert [m["path"] for m in kept_live] == [
            r"C:\Photos\iPhone\IMG_0001.HEIC",
            r"C:\Photos\iPhone\IMG_0002.HEIC",
        ]

    def test_filter_companion_pairs_ai_derivatives_and_roundtrips(self):
        from backend.scanner import filter_companion_pairs_in_set

        # 1. RAW + AI-Denoise Enhanced-DNG collapses to 1 file (protected!)
        kept_nr, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.ARW", "size": 30_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000-Enhanced-NR.dng", "size": 45_000_000},
            ],
            protect_derivatives=True,
        )
        assert [m["path"] for m in kept_nr] == [r"C:\Photos\Trip\IMG_1000.ARW"]

        # 2. RAW + HDR DNG + second RAW collapses to the two RAWs
        kept_hdr, scores_hdr = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.CR3", "size": 25_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000-HDR.dng", "size": 50_000_000},
                {"path": r"C:\Photos\Trip\IMG_1001.CR3", "size": 26_000_000},
            ],
            [100.0, 99.0, 95.0],
            protect_derivatives=True,
        )
        assert [m["path"] for m in kept_hdr] == [
            r"C:\Photos\Trip\IMG_1000.CR3",
            r"C:\Photos\Trip\IMG_1001.CR3",
        ]
        assert scores_hdr == [100.0, 95.0]

        # 3. RAW + same-stem TIF / PSD roundtrip collapses to RAW
        kept_tif, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.NEF", "size": 28_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000.tif", "size": 80_000_000},
            ],
            protect_derivatives=True,
        )
        assert [m["path"] for m in kept_tif] == [r"C:\Photos\Trip\IMG_1000.NEF"]

        kept_psd, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.NEF", "size": 28_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000.psd", "size": 90_000_000},
            ],
            protect_derivatives=True,
        )
        assert [m["path"] for m in kept_psd] == [r"C:\Photos\Trip\IMG_1000.NEF"]

        # 4. Important negative test: IMG_1000.jpg + IMG_1000_01.jpg MUST NOT collapse
        kept_neg, _ = filter_companion_pairs_in_set(
            [
                {"path": r"C:\Photos\Trip\IMG_1000.jpg", "size": 4_000_000},
                {"path": r"C:\Photos\Trip\IMG_1000_01.jpg", "size": 4_000_000},
            ],
            protect_derivatives=True,
        )
        assert [m["path"] for m in kept_neg] == [
            r"C:\Photos\Trip\IMG_1000.jpg",
            r"C:\Photos\Trip\IMG_1000_01.jpg",
        ]


class TestXmpSidecarSync:
    def test_find_xmp_sidecars(self, tmp_path):
        raw_file = tmp_path / "DSC01234.ARW"
        stem_xmp = tmp_path / "DSC01234.xmp"
        full_xmp = tmp_path / "DSC01234.ARW.xmp"
        other_xmp = tmp_path / "OTHER.xmp"
        for f in (raw_file, stem_xmp, full_xmp, other_xmp):
            f.write_text("xmp-data", encoding="utf-8")

        found = find_xmp_sidecars(str(raw_file))
        assert {os.path.normcase(p) for p in found} == {
            os.path.normcase(str(stem_xmp)),
            os.path.normcase(str(full_xmp)),
        }
        # Passing an .xmp file itself returns empty list
        assert find_xmp_sidecars(str(stem_xmp)) == []

    def test_move_files_vault_sync_xmp_and_undo(self, tmp_path, monkeypatch):
        vault_dir = tmp_path / "vault_xmp"
        vault_meta = vault_dir / "metadata.json"
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))

        src = tmp_path / "shot.CR3"
        xmp = tmp_path / "shot.xmp"
        src.write_bytes(b"raw-bytes")
        xmp.write_text("<x:xmpmeta>edit</x:xmpmeta>", encoding="utf-8")

        state = StateManager()
        cmd = MoveFilesCommand(state, {str(src)}, mode="vault", sync_xmp=True)
        assert cmd.execute() is True
        assert not src.exists()
        assert not xmp.exists()

        metadata = json.loads(vault_meta.read_text(encoding="utf-8"))
        orig_paths = {entry["original_path"] for entry in metadata.values()}
        assert str(src) in orig_paths
        assert str(xmp) in orig_paths

        assert cmd.undo() is True
        assert src.read_bytes() == b"raw-bytes"
        assert xmp.read_text(encoding="utf-8") == "<x:xmpmeta>edit</x:xmpmeta>"
        assert json.loads(vault_meta.read_text(encoding="utf-8")) == {}

    def test_move_files_quarantine_sync_xmp_and_undo(self, tmp_path):
        quarantine_dir = tmp_path / "quarantine_xmp"
        src = tmp_path / "portrait.NEF"
        xmp = tmp_path / "portrait.xmp"
        src.write_bytes(b"nef-bytes")
        xmp.write_text("<x:xmpmeta>portrait</x:xmpmeta>", encoding="utf-8")

        state = StateManager()
        cmd = MoveFilesCommand(
            state,
            {str(src)},
            mode="quarantine",
            quarantine_path=str(quarantine_dir),
            sync_xmp=True,
        )
        assert cmd.execute() is True
        assert not src.exists()
        assert not xmp.exists()
        assert len(list(quarantine_dir.iterdir())) == 2

        assert cmd.undo() is True
        assert src.read_bytes() == b"nef-bytes"
        assert xmp.read_text(encoding="utf-8") == "<x:xmpmeta>portrait</x:xmpmeta>"
        assert list(quarantine_dir.iterdir()) == []

    def test_rename_file_sync_xmp_undo_and_redo(self, tmp_path):
        src = tmp_path / "IMG_0010.ARW"
        xmp = tmp_path / "IMG_0010.xmp"
        src.write_bytes(b"arw-payload")
        xmp.write_text("<x:xmpmeta>rating5</x:xmpmeta>", encoding="utf-8")

        state = StateManager()
        cmd = RenameFileCommand(
            app_state=state,
            old_path=str(src),
            new_name="Sunset_2026.ARW",
            sync_xmp=True,
        )
        assert state.execute_command(cmd) is True
        new_src = tmp_path / "Sunset_2026.ARW"
        new_xmp = tmp_path / "Sunset_2026.xmp"
        assert not src.exists() and not xmp.exists()
        assert new_src.read_bytes() == b"arw-payload"
        assert new_xmp.read_text(encoding="utf-8") == "<x:xmpmeta>rating5</x:xmpmeta>"

        # Undo restores both
        assert state.undo() is True
        assert src.read_bytes() == b"arw-payload"
        assert xmp.read_text(encoding="utf-8") == "<x:xmpmeta>rating5</x:xmpmeta>"
        assert not new_src.exists() and not new_xmp.exists()

        # Redo re-renames both
        assert state.redo() is True
        assert new_src.read_bytes() == b"arw-payload"
        assert new_xmp.read_text(encoding="utf-8") == "<x:xmpmeta>rating5</x:xmpmeta>"
        assert not src.exists() and not xmp.exists()

    def test_consolidate_best_sync_xmp_and_undo(self, tmp_path, monkeypatch):
        vault_dir = tmp_path / "vault_cons_xmp"
        vault_meta = vault_dir / "metadata.json"
        monkeypatch.setattr(commands_mod, "VAULT_DIR", str(vault_dir))
        monkeypatch.setattr(commands_mod, "VAULT_METADATA", str(vault_meta))

        src_dir = tmp_path / "src_cons"
        target_copy = tmp_path / "target_copy"
        target_move = tmp_path / "target_move"
        src_dir.mkdir()

        best = src_dir / "master.CR3"
        best_xmp = src_dir / "master.xmp"
        dup = src_dir / "dup.CR3"
        best.write_bytes(b"master-raw")
        best_xmp.write_text("<x:xmpmeta>master</x:xmpmeta>", encoding="utf-8")
        dup.write_bytes(b"dup-raw")

        # 1. copy_best with sync_xmp=True + undo
        state = StateManager()
        plan_copy = [{"best_path": str(best), "best_protected": False, "dupe_paths": []}]
        cmd_copy = ConsolidateBestCommand(
            app_state=state,
            plan=plan_copy,
            target_dir=str(target_copy),
            action="copy_best",
            organize_by_date=False,
            sync_xmp=True,
        )
        assert cmd_copy.execute() is True
        assert (target_copy / "master.CR3").read_bytes() == b"master-raw"
        assert (target_copy / "master.xmp").read_text(encoding="utf-8") == "<x:xmpmeta>master</x:xmpmeta>"
        assert best.exists() and best_xmp.exists()

        assert cmd_copy.undo() is True
        assert not (target_copy / "master.CR3").exists()
        assert not (target_copy / "master.xmp").exists()
        assert best.exists() and best_xmp.exists()

        # 2. move_best_vault_dupes with sync_xmp=True + undo
        plan_move = [
            {"best_path": str(best), "best_protected": False, "dupe_paths": [str(dup)]}
        ]
        cmd_move = ConsolidateBestCommand(
            app_state=state,
            plan=plan_move,
            target_dir=str(target_move),
            action="move_best_vault_dupes",
            organize_by_date=False,
            sync_xmp=True,
        )
        assert cmd_move.execute() is True
        assert not best.exists() and not best_xmp.exists() and not dup.exists()
        assert (target_move / "master.CR3").read_bytes() == b"master-raw"
        assert (target_move / "master.xmp").read_text(encoding="utf-8") == "<x:xmpmeta>master</x:xmpmeta>"

        assert cmd_move.undo() is True
        assert best.read_bytes() == b"master-raw"
        assert best_xmp.read_text(encoding="utf-8") == "<x:xmpmeta>master</x:xmpmeta>"
        assert dup.read_bytes() == b"dup-raw"
        assert not (target_move / "master.CR3").exists()
        assert not (target_move / "master.xmp").exists()

