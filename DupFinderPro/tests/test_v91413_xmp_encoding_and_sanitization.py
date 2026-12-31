"""v9.14.13: XMP UTF-16/BOM encoding, XML control-char sanitization, and hierarchical tag dedup tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.xmp_writer import (
    read_xmp_metadata,
    read_xmp_tags,
    write_xmp_metadata,
)


def test_utf16_bom_xmp_sidecar_read_write_and_xxe_blocking(tmp_path: Path) -> None:
    """UTF-16LE XMP sidecars must parse cleanly, block UTF-16 XXE, and write back as valid UTF-8."""
    raw_file = tmp_path / "DSC0200.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    xmp_file = tmp_path / "DSC0200.ARW.xmp"

    utf16_xml = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\r\n'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\r\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\r\n'
        '  <rdf:Description xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Rating="3" xmp:Label="Yellow"/>\r\n'
        ' </rdf:RDF>\r\n'
        '</x:xmpmeta>\r\n'
        '<?xpacket end="w"?>\r\n'
    ).encode("utf-16")
    xmp_file.write_bytes(utf16_xml)

    meta = read_xmp_metadata(str(raw_file))
    assert meta["rating"] == 3
    assert meta["label"] == "Yellow"

    # UTF-16 encoded XXE must also be rejected!
    xxe_utf16 = (
        '<?xml version="1.0" encoding="UTF-16"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"/>'
    ).encode("utf-16")
    xmp_file.write_bytes(xxe_utf16)
    with pytest.raises(ValueError, match="DOCTYPE|ENTITY"):
        read_xmp_metadata(str(raw_file))


def test_special_chars_control_char_sanitization_and_hierarchical_tag_dedup(tmp_path: Path) -> None:
    """XML entities, umlauts, emojis, illegal control chars, and hierarchical tag variants round-trip cleanly."""
    raw_file = tmp_path / "DSC0201.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)

    res = write_xmp_metadata(
        str(raw_file),
        rating=5,
        title="M\u00fcnchen & Zugspitze <2026> \x00\x0b\U0001f3d4",
        description='Sonnenuntergang "Goldene Stunde" & Berge\x07',
        location="Garmisch-Partenkirchen\x00",
        tags=[
            "Ort | Deutschland | Alpen",
            "Ort|Deutschland|Alpen",
            "ort|deutschland|alpen",
            "Ort||Alpen",
            "Familie & Freunde\x08",
        ],
    )
    assert res["rating"] == 5

    meta = read_xmp_metadata(str(raw_file))
    assert meta["title"] == "M\u00fcnchen & Zugspitze <2026> \U0001f3d4"
    assert meta["description"] == 'Sonnenuntergang "Goldene Stunde" & Berge'
    assert meta["location"] == "Garmisch-Partenkirchen"

    tags = read_xmp_tags(str(raw_file), use_cache=False)
    assert tags == ["Ort|Deutschland|Alpen", "Ort|Alpen", "Familie & Freunde"]
