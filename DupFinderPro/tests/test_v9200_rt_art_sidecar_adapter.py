"""Tests for v9.20.0 — RawTherapee (.pp3) & ART (.arp) Read-Only Sidecar Adapter."""

from __future__ import annotations

from pathlib import Path

from backend.rt_art_adapter import find_rt_art_sidecar, read_rt_art_sidecar


SAMPLE_RT_PP3_EDITED = """[General]
Rank=4
ColorLabel=3
InTrash=false
Notes=Sunset panorama master

[Exposure]
Auto=false
Compensation=1.25
Brightness=0
Contrast=15

[Crop]
Enabled=true
X=100
Y=50
"""

SAMPLE_RT_PP3_UNTOUCHED = """[General]
Rank=0
ColorLabel=0
InTrash=false

[Exposure]
Auto=false
Compensation=0
Brightness=0
Contrast=0
Curve=0;

[Crop]
Enabled=false
"""

SAMPLE_ART_ARP_EDITED = """\ufeff[General]
Rank=5
ColorLabel=1
InTrash=false

[Log Encoding]
Enabled=true
"""

SAMPLE_ART_ARP_TRASH = """[General]
Rank=2
ColorLabel=0
InTrash=true
"""


def test_rawtherapee_pp3_edited_detection_and_ratings(tmp_path: Path) -> None:
    raw_file = tmp_path / "DSC0100.ARW"
    raw_file.write_bytes(b"FAKE_RAW")
    pp3 = tmp_path / "DSC0100.ARW.pp3"
    pp3.write_text(SAMPLE_RT_PP3_EDITED, encoding="utf-8")

    sc_path, editor = find_rt_art_sidecar(str(raw_file))
    assert sc_path is not None
    assert editor == "rawtherapee"

    info = read_rt_art_sidecar(str(raw_file))
    assert info["has_sidecar"] is True
    assert info["editor"] == "rawtherapee"
    assert info["edited"] is True
    assert info["edit_source"] == "RawTherapee (.pp3)"
    assert info["rating"] == 4
    assert info["label"] == "Green"
    assert info["in_trash"] is False
    assert info["notes"] == "Sunset panorama master"


def test_rawtherapee_pp3_untouched_default_not_flagged_as_edited(tmp_path: Path) -> None:
    raw_file = tmp_path / "DSC0101.ARW"
    raw_file.write_bytes(b"FAKE_RAW")
    (tmp_path / "DSC0101.pp3").write_text(SAMPLE_RT_PP3_UNTOUCHED, encoding="utf-8")

    info = read_rt_art_sidecar(str(raw_file))
    assert info["has_sidecar"] is True
    assert info["edited"] is False
    assert info["edit_source"] == ""
    assert info["rating"] is None
    assert info["label"] == ""


def test_art_arp_edited_and_in_trash_rejected(tmp_path: Path) -> None:
    p_edit = tmp_path / "DSC0200.ARW"
    p_edit.write_bytes(b"FAKE_RAW")
    (tmp_path / "DSC0200.ARW.arp").write_text(SAMPLE_ART_ARP_EDITED, encoding="utf-8")

    info_edit = read_rt_art_sidecar(str(p_edit))
    assert info_edit["has_sidecar"] is True
    assert info_edit["editor"] == "art"
    assert info_edit["edited"] is True
    assert info_edit["edit_source"] == "ART (.arp)"
    assert info_edit["rating"] == 5
    assert info_edit["label"] == "Red"

    p_trash = tmp_path / "DSC0201.ARW"
    p_trash.write_bytes(b"FAKE_RAW")
    (tmp_path / "DSC0201.arp").write_text(SAMPLE_ART_ARP_TRASH, encoding="utf-8")

    info_trash = read_rt_art_sidecar(str(p_trash))
    assert info_trash["in_trash"] is True
    assert info_trash["rating"] == -1


def test_missing_or_corrupt_sidecar_is_safe(tmp_path: Path) -> None:
    p_none = tmp_path / "no_sidecar.jpg"
    p_none.write_bytes(b"JPG")
    res_none = read_rt_art_sidecar(str(p_none))
    assert res_none["has_sidecar"] is False
    assert res_none["edited"] is False

    p_bad = tmp_path / "corrupt.arw"
    p_bad.write_bytes(b"RAW")
    (tmp_path / "corrupt.arw.pp3").write_bytes(b"\xff\xfe\x00\x01NOT_INI")
    res_bad = read_rt_art_sidecar(str(p_bad))
    assert res_bad["has_sidecar"] is True
    assert res_bad["edited"] is False
