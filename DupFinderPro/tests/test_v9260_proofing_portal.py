"""Tests for v9.26.0 — Read-Only LAN Proofing Server, Tokenized Sessions & Security Boundaries."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from backend.proofing_portal import ProofingPortalManager
from web_api.routers.proofing import build_proofing_router


class _DummyCtx:
    def __init__(self, mgr: ProofingPortalManager) -> None:
        self._mgr = mgr

    def get_proofing_portal(self) -> ProofingPortalManager:
        return self._mgr


def _make_sample_jpg(path: Path, color: tuple[int, int, int] = (40, 120, 200)) -> Path:
    img = Image.new("RGB", (320, 240), color)
    img.save(path, format="JPEG", quality=85)
    return path


def _make_client(tmp_path: Path) -> tuple[TestClient, ProofingPortalManager]:
    mgr = ProofingPortalManager(state_file=tmp_path / "proofing_sessions.json")
    app = FastAPI()
    app.include_router(build_proofing_router(_DummyCtx(mgr), {}))
    return TestClient(app), mgr


def test_proofing_session_lifecycle_path_isolation_and_votes(tmp_path: Path) -> None:
    p1 = _make_sample_jpg(tmp_path / "wedding_01.jpg", (200, 80, 60))
    p2 = _make_sample_jpg(tmp_path / "wedding_02.jpg", (60, 180, 90))
    secret = _make_sample_jpg(tmp_path / "private_tax_doc.jpg", (10, 10, 10))

    client, _mgr = _make_client(tmp_path)

    # 1. Create open (no-PIN) proofing session strictly scoped to p1 & p2
    res = client.post(
        "/api/proofing/sessions",
        json={"title": "Family Proofing", "paths": [str(p1), str(p2)], "ttl_hours": 4.0},
    )
    assert res.status_code == 200
    sess = res.json()["session"]
    token = sess["token"]
    assert sess["photo_count"] == 2
    assert sess["pin_required"] is False
    assert sess["url"] == f"/proofing/{token}"

    # 2. Client HTML shell renders with strict security headers and zero raw paths
    page = client.get(f"/proofing/{token}")
    assert page.status_code == 200
    assert "Family Proofing" in page.text
    assert str(tmp_path) not in page.text
    assert page.headers.get("x-frame-options") == "DENY"
    assert page.headers.get("x-content-type-options") == "nosniff"

    # 3. Client items list uses opaque IDs (p0001/p0002) and NEVER leaks host paths
    items_res = client.get(f"/proofing/{token}/api/items")
    assert items_res.status_code == 200
    body = items_res.json()
    assert body["count"] == 2
    assert [it["photo_id"] for it in body["items"]] == ["p0001", "p0002"]
    assert [it["filename"] for it in body["items"]] == ["wedding_01.jpg", "wedding_02.jpg"]
    assert str(tmp_path) not in items_res.text

    # 4. Thumb works for allowlisted photo_id, strictly 404 for unknown/traversal/outside path
    ok_thumb = client.get(f"/proofing/{token}/api/thumb/p0001")
    assert ok_thumb.status_code == 200
    assert ok_thumb.headers["content-type"] == "image/jpeg"
    assert len(ok_thumb.content) > 100

    assert client.get(f"/proofing/{token}/api/thumb/p9999").status_code == 404
    assert client.get(f"/proofing/{token}/api/thumb/{secret.name}").status_code == 404

    # 5. Client submits favorite + 5-star vote + note; desktop feedback maps back to real path
    vote_res = client.post(
        f"/proofing/{token}/api/vote/p0002",
        json={"favorite": True, "rating": 5, "note": "Print this one!", "reviewer": "Anna"},
    )
    assert vote_res.status_code == 200
    assert vote_res.json()["vote"]["favorite"] is True
    assert vote_res.json()["vote"]["rating"] == 5

    fb = client.get(f"/api/proofing/sessions/{token}/feedback")
    assert fb.status_code == 200
    fb_items = fb.json()["items"]
    assert fb_items[1]["path"] == str(p2.resolve())
    assert fb_items[1]["vote"]["note"] == "Print this one!"
    assert fb_items[1]["vote"]["reviewer"] == "Anna"

    # 6. Revoking session immediately blocks client access (410 Gone)
    rev = client.delete(f"/api/proofing/sessions/{token}")
    assert rev.status_code == 200
    assert client.get(f"/proofing/{token}").status_code == 410
    assert client.get(f"/proofing/{token}/api/items").status_code == 410
    assert client.post(f"/proofing/{token}/api/vote/p0001", json={"favorite": True}).status_code == 410


def test_proofing_pin_gate_and_cookie_security(tmp_path: Path) -> None:
    p1 = _make_sample_jpg(tmp_path / "portrait.jpg")
    client, _mgr = _make_client(tmp_path)

    res = client.post(
        "/api/proofing/sessions",
        json={"title": "Client Shoot", "paths": [str(p1)], "pin": "4829"},
    )
    assert res.status_code == 200
    token = res.json()["session"]["token"]
    assert res.json()["session"]["pin_required"] is True

    # Unauthenticated API access strictly rejected (401)
    assert client.get(f"/proofing/{token}/api/items").status_code == 401
    assert client.get(f"/proofing/{token}/api/thumb/p0001").status_code == 401
    assert client.post(f"/proofing/{token}/api/vote/p0001", json={"favorite": True}).status_code == 401

    # Wrong PIN rejected (403)
    bad = client.post(f"/proofing/{token}/unlock", json={"pin": "0000"})
    assert bad.status_code == 403

    # Correct PIN sets HttpOnly; SameSite=Strict cookie & unlocks read-only API
    good = client.post(f"/proofing/{token}/unlock", json={"pin": "4829"})
    assert good.status_code == 200
    set_cookie = good.headers.get("set-cookie", "").lower()
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie

    unlocked_items = client.get(f"/proofing/{token}/api/items")
    assert unlocked_items.status_code == 200
    assert unlocked_items.json()["count"] == 1


def test_proofing_selective_photo_ids_xmp_sync(tmp_path: Path) -> None:
    p1 = _make_sample_jpg(tmp_path / "keep_vote.jpg")
    p2 = _make_sample_jpg(tmp_path / "reject_vote.jpg")
    client, _mgr = _make_client(tmp_path)

    res = client.post(
        "/api/proofing/sessions",
        json={"title": "Review Filter", "paths": [str(p1), str(p2)]},
    )
    assert res.status_code == 200
    token = res.json()["session"]["token"]

    assert client.post(
        f"/proofing/{token}/api/vote/p0001",
        json={"favorite": True, "rating": 4, "note": "Great", "reviewer": "Alex"},
    ).status_code == 200
    assert client.post(
        f"/proofing/{token}/api/vote/p0002",
        json={"favorite": True, "rating": 5, "note": "Skip me", "reviewer": "Alex"},
    ).status_code == 200

    # Only sync accepted p0001 (exclude rejected p0002) and verify real .xmp write
    sync_res = client.post(
        f"/api/proofing/sessions/{token}/sync-xmp",
        json={"dry_run": False, "photo_ids": ["p0001"]},
    )
    assert sync_res.status_code == 200
    data = sync_res.json()
    assert data["synced_count"] == 1
    assert [row["photo_id"] for row in data["synced"]] == ["p0001"]
    row = data["synced"][0]
    assert row["label"] == "Green"
    assert row["final_label"] == "Green"
    assert row["final_rating"] == 4
    assert "GlassBox|Proofing|Favorite" in (row["final_tags"] or [])
    assert Path(row["xmp_path"]).is_file()
    assert not (tmp_path / "reject_vote.xmp").exists()
