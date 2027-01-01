"""Tests for v9.18.0 — XMP/IPTC Metadata Templates & Copyright Presets."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from backend.xmp_templates import XmpTemplateStore
from backend.xmp_writer import read_xmp_bundle, read_xmp_metadata, write_xmp_template_fields
from web_api import server as srv


DARKTABLE_XMP_WITH_HISTORY = """<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="XMP Core 4.4.0-Exiv2">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:xmp="http://ns.adobe.com/xap/1.0/"
    xmlns:darktable="http://darktable.sf.net/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmp:Rating="4">
   <darktable:history>
    <rdf:Seq>
     <rdf:li darktable:num="0" darktable:operation="exposure" darktable:enabled="1"/>
    </rdf:Seq>
   </darktable:history>
   <dc:subject>
    <rdf:Bag>
     <rdf:li>existing-tag</rdf:li>
    </rdf:Bag>
   </dc:subject>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>
"""


def _make_photo(path: Path) -> str:
    img = Image.new("RGB", (32, 32), (60, 100, 140))
    img.save(path, format="JPEG")
    return str(path)


def test_write_xmp_template_fields_preserves_darktable_history_and_merges_tags(
    tmp_path: Path,
) -> None:
    photo = tmp_path / "alps.jpg"
    _make_photo(photo)
    xmp = tmp_path / "alps.jpg.xmp"
    xmp.write_text(DARKTABLE_XMP_WITH_HISTORY, encoding="utf-8")

    res = write_xmp_template_fields(
        str(photo),
        creator="David Photographer",
        rights="© 2027 David Photographer. All rights reserved.",
        usage_terms="Editorial use only",
        location="Zermatt, Switzerland",
        tags=["Switzerland", "Alps|Valais"],
        overwrite_existing=False,
    )
    assert res["ok"] is True
    assert set(res["fields_applied"]) == {"creator", "rights", "usage_terms", "location", "tags"}

    # Verify darktable:history, rating=4, and existing-tag are 100% preserved!
    raw_xmp = xmp.read_text(encoding="utf-8")
    assert "darktable:history" in raw_xmp
    assert 'darktable:operation="exposure"' in raw_xmp

    meta = read_xmp_metadata(str(photo))
    assert meta["rating"] == 4
    assert meta["creator"] == "David Photographer"
    assert meta["rights"] == "© 2027 David Photographer. All rights reserved."
    assert meta["usage_terms"] == "Editorial use only"
    assert meta["location"] == "Zermatt, Switzerland"

    bundle = read_xmp_bundle(str(photo), use_cache=False)
    assert bundle["xmp_edited"] is True
    assert "existing-tag" in bundle["tags"]
    assert "Switzerland" in bundle["tags"]
    assert "Alps|Valais" in bundle["tags"]

    # Non-destructive merge (overwrite_existing=False) must NOT overwrite populated creator/rights
    write_xmp_template_fields(
        str(photo),
        creator="Someone Else",
        rights="Different Copyright",
        overwrite_existing=False,
    )
    meta2 = read_xmp_metadata(str(photo))
    assert meta2["creator"] == "David Photographer"
    assert meta2["rights"] == "© 2027 David Photographer. All rights reserved."

    # Explicit overwrite_existing=True updates creator while still keeping darktable:history & rating
    write_xmp_template_fields(
        str(photo),
        creator="Studio Updated",
        overwrite_existing=True,
    )
    meta3 = read_xmp_metadata(str(photo))
    assert meta3["creator"] == "Studio Updated"
    assert meta3["rating"] == 4


def test_xmp_template_store_crud_and_sanitization(tmp_path: Path) -> None:
    store = XmpTemplateStore(str(tmp_path / "xmp_templates.json"))
    assert store.list_templates() == []

    created = store.upsert_template(
        {
            "name": "2027 Copyright\x00",
            "creator": "David\x07",
            "rights": "© 2027 David",
            "usage_terms": "Personal Archive",
            "location": "Bern",
            "tags": ["travel", "travel", "switzerland"],
        }
    )
    assert created["name"] == "2027 Copyright"
    assert created["creator"] == "David"
    assert created["tags"] == ["travel", "switzerland"]

    fetched = store.get_template(created["id"])
    assert fetched is not None
    assert fetched["rights"] == "© 2027 David"

    assert store.delete_template(created["id"]) is True
    assert store.list_templates() == []


def test_api_xmp_templates_crud_and_apply_with_protected_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "app_cfg"
    app_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(srv, "APP_DIR", str(app_dir))
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(app_dir / "settings.json"))
    monkeypatch.setattr(srv, "SESSIONS_DIR", str(app_dir / "sessions"))
    monkeypatch.setattr(srv, "LAST_SESSION_FILE", str(app_dir / "sessions" / "last_session.json"))
    monkeypatch.setattr(srv, "PROFILES_DIR", str(app_dir / "profiles"))
    monkeypatch.setattr(srv, "EXPORTS_DIR", str(app_dir / "exports"))
    monkeypatch.setattr(srv, "VAULT_DIR", str(app_dir / "vault"))
    monkeypatch.setattr(srv, "VAULT_METADATA", str(app_dir / "vault" / "metadata.json"))
    monkeypatch.setattr(srv, "LOG_FILE", str(app_dir / "app.log"))

    shoot_dir = tmp_path / "shoot"
    shoot_dir.mkdir()
    prot_dir = tmp_path / "protected"
    prot_dir.mkdir()
    p1 = _make_photo(shoot_dir / "shot1.jpg")
    p_prot = _make_photo(prot_dir / "master.jpg")

    app = srv.create_app()
    with TestClient(app) as client:
        ctx = app.state.ctx
        with ctx.lock:
            ctx.folders = [os.path.normpath(str(shoot_dir)), os.path.normpath(str(prot_dir))]
            ctx.protected_folders = [os.path.normpath(str(prot_dir))]

        # 1. Create template
        r_create = client.post(
            "/api/xmp/templates",
            json={
                "name": "Standard 2027",
                "creator": "David",
                "rights": "© 2027 David",
                "usage_terms": "All Rights Reserved",
                "location": "Switzerland",
                "tags": ["2027", "Portfolio"],
            },
        )
        assert r_create.status_code == 200, r_create.text
        tpl_id = r_create.json()["template"]["id"]

        # 2. List templates
        r_list = client.get("/api/xmp/templates")
        assert r_list.status_code == 200
        assert r_list.json()["count"] == 1

        # 3. Apply template to allowed photo
        r_apply = client.post(
            "/api/xmp/templates/apply",
            json={"template_id": tpl_id, "paths": [p1]},
        )
        assert r_apply.status_code == 200, r_apply.text
        assert r_apply.json()["updated"] == 1
        m = read_xmp_metadata(p1)
        assert m["creator"] == "David"
        assert m["rights"] == "© 2027 David"
        assert m["usage_terms"] == "All Rights Reserved"

        # 4. Protected folder blocked with 403
        r_prot = client.post(
            "/api/xmp/templates/apply",
            json={"template_id": tpl_id, "paths": [p_prot]},
        )
        assert r_prot.status_code == 403

        # 5. Delete template
        r_del = client.delete(f"/api/xmp/templates/{tpl_id}")
        assert r_del.status_code == 200
        assert client.get("/api/xmp/templates").json()["count"] == 0
