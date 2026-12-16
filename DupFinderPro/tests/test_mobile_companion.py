"""Tests for DupFinder Pro v9.11.0 — Offline QR SVG & Isolated LAN Mobile Companion."""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

from backend import mobile_companion, qr_svg
from backend.library_store import LibraryStore
import web_api.server as web_server


def _make_sample_jpeg(path: Path, color: tuple[int, int, int] = (40, 120, 210)) -> bytes:
    img = Image.new("RGB", (320, 240), color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


class _DummyCtx:
    """Minimal AppContext stub for isolated Mobile Companion sub-app tests."""

    def __init__(self, store: LibraryStore) -> None:
        self._store = store
        self.lock = __import__("threading").RLock()
        self.darktable_adapter = None
        self.lightroom_index = None
        self.folders: list[str] = []
        self.duplicates: list[Any] = []
        self.state = type("S", (), {"processed_paths": set()})()

    def get_library_store(self) -> LibraryStore:
        return self._store

    def get_settings(self) -> dict:
        return {
            "xmp_sidecar_naming": "filename",
            "show_catalog_edited_previews": False,
        }


def test_offline_qr_svg_vectors_and_data_uri():
    # ISO/IEC 18004 Format Information BCH vectors for ECC M (00) + mask 0..7
    assert qr_svg._format_bits_for_mask(0) == 0b101010000010010
    assert qr_svg._format_bits_for_mask(7) == 0b100101010100000
    assert qr_svg._version_bits(7) == 0b000111110010010100
    assert qr_svg._rs_remainder(
        [32, 91, 11, 120, 209, 114, 220, 77, 67, 64, 236, 17, 236, 17, 236, 17],
        10,
    ) == [196, 35, 39, 119, 235, 215, 231, 226, 93, 23]

    url = "http://192.168.178.25:54321/mobile?token=AbCdEfGhIjKlMnOpQrStUvWx"
    svg = qr_svg.render_qr_svg(url)
    assert svg.startswith("<svg ")
    assert 'shape-rendering="crispEdges"' in svg
    assert "<path d=" in svg

    uri = qr_svg.render_qr_data_uri(url)
    assert uri.startswith("data:image/svg+xml;base64,")


def test_mobile_subapp_auth_safe_scope_culling_and_downloads(tmp_path):
    lib_root = tmp_path / "photos"
    lib_root.mkdir()
    outside_dir = tmp_path / "secret"
    outside_dir.mkdir()

    photo1 = lib_root / "IMG_001.jpg"
    photo2 = lib_root / "IMG_002.jpg"
    secret_file = outside_dir / "private.jpg"
    raw1 = _make_sample_jpeg(photo1, (20, 140, 220))
    _make_sample_jpeg(photo2, (220, 80, 40))
    _make_sample_jpeg(secret_file, (10, 10, 10))

    store = LibraryStore(tmp_path / "library.db")
    try:
        rid = store.add_root(str(lib_root))["id"]
        store.upsert_items(
            [
                {
                    "canonical_path": str(photo1),
                    "root_id": rid,
                    "filename": photo1.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "size": len(raw1),
                    "width": 320,
                    "height": 240,
                },
                {
                    "canonical_path": str(photo2),
                    "root_id": rid,
                    "filename": photo2.name,
                    "ext": ".jpg",
                    "media_type": "image",
                    "size": photo2.stat().st_size,
                    "width": 320,
                    "height": 240,
                },
            ]
        )

        ctx = _DummyCtx(store)
        mgr = mobile_companion.MobileCompanionManager(ctx)
        token, _ = mgr._issue_token_locked()

        subapp = mobile_companion.create_mobile_subapp(mgr, ctx)
        with TestClient(subapp) as client:
            # 1. Unauthenticated API access -> 401
            assert client.get("/mobile/api/status").status_code == 401
            assert client.get("/mobile/api/photos").status_code == 401

            # 2. Safe-Scope: desktop destructive/settings routes do NOT exist on LAN sub-app
            assert client.post("/api/actions/delete", json={"paths": [str(photo1)]}).status_code == 404
            assert client.get("/api/settings").status_code == 404

            # 3. One-time token pairing sets HttpOnly cookie and redirects to /mobile
            r_pair = client.get(f"/mobile?token={token}", follow_redirects=False)
            assert r_pair.status_code == 302
            assert r_pair.headers["location"] == "/mobile"
            set_cookie = r_pair.headers.get("set-cookie", "").lower()
            assert mobile_companion.MOBILE_COOKIE_NAME in set_cookie
            assert "httponly" in set_cookie
            assert "samesite=strict" in set_cookie

            # 4. Replay of consumed one-time token must NOT grant a second session
            with TestClient(subapp) as second_client:
                r_replay = second_client.get(f"/mobile?token={token}", follow_redirects=False)
                assert r_replay.status_code == 200  # falls through to unpaired HTML, no cookie
                assert second_client.get("/mobile/api/status").status_code == 401

            # 5. Authenticated status & photos list
            r_st = client.get("/mobile/api/status")
            assert r_st.status_code == 200
            st_data = r_st.json()
            assert st_data["paired"] is True
            assert st_data["library_total"] == 2

            r_list = client.get("/mobile/api/photos?scope=all")
            assert r_list.status_code == 200
            assert len(r_list.json()["items"]) == 2

            # 6. Path scoping: outside Library root -> 403
            assert client.get(f"/mobile/api/preview?path={secret_file}").status_code == 403
            assert client.get(f"/mobile/api/download?path={secret_file}").status_code == 403
            assert client.post("/mobile/api/mark", json={"path": str(secret_file), "mark": "winner"}).status_code == 403
            assert client.post("/mobile/api/rate", json={"path": str(secret_file), "rating": 5}).status_code == 403

            # 7. Preview & Single Download
            r_prev = client.get(f"/mobile/api/preview?path={photo1}&max_dim=480")
            assert r_prev.status_code == 200
            assert r_prev.headers["content-type"] == "image/jpeg"
            assert len(r_prev.content) > 100

            r_dl = client.get(f"/mobile/api/download?path={photo1}")
            assert r_dl.status_code == 200
            assert r_dl.content == raw1

            # 8. Couch-Culling: Winner mark + Non-Destructive XMP 5★ rating
            r_win = client.post("/mobile/api/mark", json={"path": str(photo1), "mark": "winner"})
            assert r_win.status_code == 200
            assert r_win.json()["survey_mark"] == "winner"

            r_rate = client.post("/mobile/api/rate", json={"path": str(photo1), "rating": 5})
            assert r_rate.status_code == 200
            assert r_rate.json()["xmp_rating"] == 5
            assert photo1.read_bytes() == raw1  # Original photo 100% untouched!
            xmp_path = Path(f"{photo1}.xmp")
            assert xmp_path.is_file()
            assert 'xmp:Rating="5"' in xmp_path.read_text(encoding="utf-8")

            # 9. Batch ZIP download of Winners
            r_zip = client.post("/mobile/api/download-zip", json={"scope": "winners"})
            assert r_zip.status_code == 200
            assert r_zip.headers["content-type"] == "application/zip"
            with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
                assert zf.namelist() == ["IMG_001.jpg"]
                assert zf.read("IMG_001.jpg") == raw1

            # 10. Disconnect All immediately revokes session cookie
            mgr.disconnect_all()
            assert client.get("/mobile/api/status").status_code == 401
    finally:
        pass


def test_desktop_mobile_companion_control_endpoints_and_capabilities(tmp_path, monkeypatch):
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    # Avoid real LAN interface dependencies in CI/sandbox by offering 127.0.0.1 for start test
    monkeypatch.setattr(
        mobile_companion,
        "detect_local_lan_ips",
        lambda: [{"ip": "127.0.0.1", "primary": True, "label": "127.0.0.1 (Test)"}],
    )

    app = web_server.create_app()
    with TestClient(app) as client:
        caps = client.get("/api/capabilities").json()
        assert caps["mobile_companion"] is True

        st0 = client.get("/api/mobile-companion/status").json()
        assert st0["running"] is False
        assert st0["device_count"] == 0

        r_start = client.post("/api/mobile-companion/start", json={"bind_ip": "127.0.0.1"})
        assert r_start.status_code == 200
        st1 = r_start.json()
        assert st1["running"] is True
        assert st1["port"] > 0
        assert st1["token_active"] is True
        assert st1["qr_svg_data_uri"].startswith("data:image/svg+xml;base64,")

        r_regen = client.post("/api/mobile-companion/regenerate-token")
        assert r_regen.status_code == 200
        assert r_regen.json()["pair_url"] != st1["pair_url"]

        r_stop = client.post("/api/mobile-companion/stop")
        assert r_stop.status_code == 200
        assert r_stop.json()["running"] is False

        custom_import = tmp_path / "phone_in"
        r_dir = client.post("/api/mobile-companion/import-dir", json={"path": str(custom_import)})
        assert r_dir.status_code == 200
        assert r_dir.json()["import_dir"] == str(custom_import)
        assert custom_import.is_dir()


def test_mobile_phone_to_pc_streaming_upload_and_xxhash_dedup(tmp_path):
    lib_root = tmp_path / "photos"
    lib_root.mkdir()
    import_dir = tmp_path / "phone_import"
    import_dir.mkdir()

    existing_lib_photo = lib_root / "LIB_EXISTING.jpg"
    existing_lib_bytes = _make_sample_jpeg(existing_lib_photo, (90, 90, 200))

    import xxhash

    existing_digest = xxhash.xxh64(existing_lib_bytes).hexdigest()

    store = LibraryStore(tmp_path / "library.db")
    rid = store.add_root(str(lib_root))["id"]
    store.upsert_items(
        [
            {
                "canonical_path": str(existing_lib_photo),
                "root_id": rid,
                "filename": existing_lib_photo.name,
                "ext": ".jpg",
                "media_type": "image",
                "size": len(existing_lib_bytes),
                "width": 320,
                "height": 240,
            }
        ]
    )
    mid = store.query_items(limit=5)["items"][0]["id"]
    store.update_integrity_batch(
        [
            {
                "id": mid,
                "integrity_status": "ok",
                "update_baseline": True,
                "xxhash": existing_digest,
                "xxhash_size": len(existing_lib_bytes),
            }
        ]
    )

    ctx = _DummyCtx(store)
    mgr = mobile_companion.MobileCompanionManager(ctx)
    mgr.set_import_dir(str(import_dir))
    token, _ = mgr._issue_token_locked()
    subapp = mobile_companion.create_mobile_subapp(mgr, ctx)

    new_photo_bytes = _make_sample_jpeg(tmp_path / "src_phone_1.jpg", (210, 120, 40))
    different_same_name_bytes = _make_sample_jpeg(tmp_path / "src_phone_2.jpg", (40, 210, 120))

    with TestClient(subapp) as client:
        # Pair session
        assert client.get(f"/mobile?token={token}", follow_redirects=False).status_code == 302

        # 1. Disallowed executable upload -> 400
        r_bad = client.post(
            "/mobile/api/upload?filename=malware.exe",
            content=b"MZ1234",
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_bad.status_code == 400

        # 2. Brand-new photo from phone -> imported cleanly
        r_up1 = client.post(
            "/mobile/api/upload?filename=IMG_PHONE.jpg",
            content=new_photo_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_up1.status_code == 200
        d1 = r_up1.json()
        assert d1["status"] == "imported"
        assert (import_dir / "IMG_PHONE.jpg").read_bytes() == new_photo_bytes

        # 3. Re-uploading identical bytes under a DIFFERENT filename -> instant xxHash64 duplicate skip!
        r_dup_dir = client.post(
            "/mobile/api/upload?filename=RENAMED_COPY.jpg",
            content=new_photo_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_dup_dir.status_code == 200
        assert r_dup_dir.json()["status"] == "duplicate_skipped"
        assert not (import_dir / "RENAMED_COPY.jpg").exists()

        # 4. Uploading a photo already indexed in library.db -> instant xxHash64 duplicate skip!
        r_dup_lib = client.post(
            "/mobile/api/upload?filename=FROM_PHONE_OLD.jpg",
            content=existing_lib_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_dup_lib.status_code == 200
        assert r_dup_lib.json()["status"] == "duplicate_skipped"
        assert not (import_dir / "FROM_PHONE_OLD.jpg").exists()

        # 5. Same filename with DIFFERENT bytes -> collision-safe IMG_PHONE_1.jpg
        r_col = client.post(
            "/mobile/api/upload?filename=IMG_PHONE.jpg",
            content=different_same_name_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_col.status_code == 200
        assert r_col.json()["status"] == "imported"
        assert r_col.json()["filename"] == "IMG_PHONE_1.jpg"
        assert (import_dir / "IMG_PHONE_1.jpg").read_bytes() == different_same_name_bytes

        # 6. Manager stats reflect 2 imported, 2 duplicates skipped
        st = mgr.get_status()
        assert st["import_stats"]["imported"] == 2
        assert st["import_stats"]["duplicates_skipped"] == 2

        # 7. Active Session scan photos (not indexed in Library) appear under scope=session!
        session_dir = tmp_path / "adhoc_session"
        session_dir.mkdir()
        sess_photo = session_dir / "SESS_001.jpg"
        sess_bytes = _make_sample_jpeg(sess_photo, (180, 50, 180))
        ctx.folders = [str(session_dir)]
        ctx.duplicates = [{"metas": [{"path": str(sess_photo), "name": sess_photo.name}]}]

        r_st2 = client.get("/mobile/api/status")
        assert r_st2.status_code == 200
        assert r_st2.json()["session_count"] == 1

        r_sess = client.get("/mobile/api/photos?scope=session")
        assert r_sess.status_code == 200
        sess_items = r_sess.json()["items"]
        assert len(sess_items) == 1
        assert sess_items[0]["filename"] == "SESS_001.jpg"

        r_sess_prev = client.get(f"/mobile/api/preview?path={sess_photo}&max_dim=480")
        assert r_sess_prev.status_code == 200
        assert r_sess_prev.headers["content-type"] == "image/jpeg"

        r_sess_zip = client.post("/mobile/api/download-zip", json={"scope": "session"})
        assert r_sess_zip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_sess_zip.content), "r") as zf:
            assert zf.namelist() == ["SESS_001.jpg"]
            assert zf.read("SESS_001.jpg") == sess_bytes


def test_mobile_phone_to_pc_upload_auto_indexes_when_import_dir_in_library(tmp_path):
    """Uploading a phone photo into a Library root auto-indexes it into library.db."""
    lib_root = tmp_path / "library_photos"
    lib_root.mkdir()
    import_sub = lib_root / "PhoneImports"
    import_sub.mkdir()

    store = LibraryStore(tmp_path / "library.db")
    store.add_root(str(lib_root))

    ctx = _DummyCtx(store)
    mgr = mobile_companion.MobileCompanionManager(ctx)
    mgr.set_import_dir(str(import_sub))
    token, _ = mgr._issue_token_locked()
    subapp = mobile_companion.create_mobile_subapp(mgr, ctx)

    photo_bytes = _make_sample_jpeg(tmp_path / "src_auto_index.jpg", (50, 180, 90))

    with TestClient(subapp) as client:
        assert client.get(f"/mobile?token={token}", follow_redirects=False).status_code == 302

        r_up = client.post(
            "/mobile/api/upload?filename=PHONE_AUTO_01.jpg",
            content=photo_bytes,
            headers={"Content-Type": "application/octet-stream"},
        )
        assert r_up.status_code == 200
        payload = r_up.json()
        assert payload["status"] == "imported"
        assert payload.get("library_indexed") is True
        saved_path = import_sub / "PHONE_AUTO_01.jpg"
        assert saved_path.is_file()

        # Verify the newly uploaded photo is immediately indexed in library.db
        res = store.query_items(limit=20)
        filenames = [it["filename"] for it in res["items"]]
        assert "PHONE_AUTO_01.jpg" in filenames
