"""v9.14.12: darktable & Lightroom XMP interoperability tests (colorlabels, ratings, reject -1)."""

from __future__ import annotations

from pathlib import Path

from backend.xmp_writer import (
    detect_xmp_develop_edits,
    read_xmp_metadata,
    write_xmp_metadata,
)

_SAMPLE_DARKTABLE_XMP = """<?xml version="1.0" encoding="UTF-8"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
    xmp:Rating="-1"
    darktable:xmp_version="5">
   <darktable:colorlabels>
    <rdf:Seq>
     <rdf:li>2</rdf:li>
    </rdf:Seq>
   </darktable:colorlabels>
   <darktable:history>
    <rdf:Seq>
     <rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/>
    </rdf:Seq>
   </darktable:history>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
"""


def test_read_darktable_colorlabels_and_reject_rating(tmp_path: Path) -> None:
    """Reading a darktable .ARW.xmp with numeric colorlabel=2 and Rating=-1 maps to Green and -1."""
    raw_file = tmp_path / "DSC0100.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    xmp_file = tmp_path / "DSC0100.ARW.xmp"
    xmp_file.write_text(_SAMPLE_DARKTABLE_XMP, encoding="utf-8")

    meta = read_xmp_metadata(str(raw_file))
    assert meta["rating"] == -1
    assert meta["label"] == "Green"

    dev = detect_xmp_develop_edits(str(raw_file))
    assert dev["xmp_edited"] is True
    assert dev["edit_source"] == "darktable XMP"


def test_write_xmp_syncs_darktable_colorlabels_and_preserves_history(tmp_path: Path) -> None:
    """Writing label/rating updates both xmp:Label and darktable:colorlabels without touching history."""
    raw_file = tmp_path / "DSC0101.ARW"
    raw_file.write_bytes(b"II*\x00" + b"\x00" * 64)
    xmp_file = tmp_path / "DSC0101.ARW.xmp"
    xmp_file.write_text(_SAMPLE_DARKTABLE_XMP, encoding="utf-8")

    # Change from Green (2) / -1 to Blue (3) / 4 stars
    res = write_xmp_metadata(str(raw_file), rating=4, label="Blue")
    assert res["rating"] == 4
    assert res["label"] == "Blue"

    raw_xml = xmp_file.read_text(encoding="utf-8")
    assert 'xmp:Label="Blue"' in raw_xml
    assert "<rdf:li>3</rdf:li>" in raw_xml
    assert 'darktable:operation="exposure"' in raw_xml

    # Clear color label and set Reject (-1)
    res2 = write_xmp_metadata(str(raw_file), rating=-1, label="")
    assert res2["rating"] == -1
    assert res2["label"] == ""
    raw_xml2 = xmp_file.read_text(encoding="utf-8")
    assert 'xmp:Rating="-1"' in raw_xml2
    assert "colorlabels" not in raw_xml2
    assert 'darktable:operation="exposure"' in raw_xml2

    re_read = read_xmp_metadata(str(raw_file))
    assert re_read["rating"] == -1
    assert re_read["label"] == ""
