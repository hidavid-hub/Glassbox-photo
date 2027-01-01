"""Tests for v9.26.1 — Interactive Proofing Gallery UI & Non-Destructive XMP Sync."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.proofing_portal import ProofingPortalManager
from backend.xmp_writer import read_xmp_metadata, read_xmp_tags
from web_api.routers.proofing import build_proofing_router


class _DummyCtx:
    def __init__(self, mgr: ProofingPortalManager) -> None:
        self._mgr = mgr

    def get_proofing_portal(self) -> ProofingPortalManager:
        return self._mgr


def _make_jpg(path: Path) -> Path:
    Image.new("RGB", (240, 180), (90, 140, 210)).save(path, format="JPEG", quality=85)
    return path


def _make_client(tmp_path: Path) -> TestClient:
    mgr = ProofingPortalManager(state_file=tmp_path / "proofing_sessions.json")
    app = FastAPI()
    app.include_router(build_proofing_router(_DummyCtx(mgr), {}))
    return TestClient(app)


def test_proofing_interactive_ui_js_and_xmp_sync(tmp_path: Path) -> None:
    p1 = _make_jpg(tmp_path / "family_01.jpg")
    p2 = _make_jpg(tmp_path / "family_02.jpg")
    client = _make_client(tmp_path)

    create = client.post(
        "/api/proofing/sessions",
        json={"title": "Holiday Album", "paths": [str(p1), str(p2)], "pin": "1357"},
    )
    assert create.status_code == 200
    token = create.json()["session"]["token"]

    # Locked session must block /app.js until PIN unlock
    assert client.get(f"/proofing/{token}/app.js").status_code == 401

    # Unlock with PIN
    assert client.post(f"/proofing/{token}/unlock", json={"pin": "1357"}).status_code == 200

    # HTML references external CSP-safe /app.js (zero inline script)
    page = client.get(f"/proofing/{token}")
    assert page.status_code == 200
    assert f'/proofing/{token}/app.js' in page.text
    assert 'id="proof-filters"' in page.text
    assert 'id="proof-lightbox"' in page.text

    js_res = client.get(f"/proofing/{token}/app.js")
    assert js_res.status_code == 200
    assert "application/javascript" in js_res.headers.get("content-type", "")
    assert "saveVote" in js_res.text

    # Submit client favorite + 5-star vote + reviewer note on p1
    v_res = client.post(
        f"/proofing/{token}/api/vote/p0001",
        json={"favorite": True, "rating": 5, "note": "Frame for Grandma", "reviewer": "Lena"},
    )
    assert v_res.status_code == 200

    # Dry-run sync must NOT create any .xmp file yet
    dry = client.post(f"/api/proofing/sessions/{token}/sync-xmp", json={"dry_run": True})
    assert dry.status_code == 200
    assert dry.json()["synced_count"] == 1
    assert not (tmp_path / "family_01.jpg.xmp").exists()

    # Live sync writes non-destructive .xmp sidecar with rating, tag, and description
    applied = client.post(
        f"/api/proofing/sessions/{token}/sync-xmp",
        json={"naming": "darktable", "dry_run": False},
    )
    assert applied.status_code == 200
    assert applied.json()["synced_count"] == 1
    xmp_file = tmp_path / "family_01.jpg.xmp"
    assert xmp_file.is_file()

    meta = read_xmp_metadata(str(p1))
    assert meta["rating"] == 5
    assert "GlassBox|Proofing|Favorite" in read_xmp_tags(str(p1))
    assert "[Lena] Frame for Grandma" in (meta.get("description") or "")
    # p2 had no votes -> untouched
    assert not (tmp_path / "family_02.jpg.xmp").exists()
