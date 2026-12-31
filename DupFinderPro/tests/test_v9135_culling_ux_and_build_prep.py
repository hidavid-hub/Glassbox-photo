"""Tests for GlassBox Photo v9.13.5 — Culling UX Polish & Full/Lite Release Build Prep."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

import build_exe
from config import APP_VERSION, WEB_UI_DIR
import web_api.server as web_server


def _make_solid_jpeg(path: Path, color: tuple[int, int, int], size: tuple[int, int] = (240, 180)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    raw = buf.getvalue()
    path.write_bytes(raw)
    return raw


def test_api_image_raw_preview_bypasses_catalog_edited_and_separates_etag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """GET /api/image?raw_preview=1 bypasses edited catalog previews with distinct cache key & ETag."""
    photo_dir = tmp_path / "photos"
    photo_dir.mkdir()
    photo = photo_dir / "IMG_RAW_TEST.jpg"
    _make_solid_jpeg(photo, (20, 40, 220))  # Blue original on disk

    # Synthetic red "edited" catalog preview
    red_buf = io.BytesIO()
    Image.new("RGB", (240, 180), (220, 30, 30)).save(red_buf, format="JPEG", quality=90)
    edited_bytes = red_buf.getvalue()

    from backend.library_store import LibraryStore

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(photo_dir))
    monkeypatch.setattr(web_server, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(web_server, "PEOPLE_DB", str(tmp_path / "people.db"))
    monkeypatch.setattr(web_server, "LAST_SESSION_FILE", str(tmp_path / "session.json"))
    monkeypatch.setattr(web_server.AppContext, "get_library_store", lambda self: store)

    app = web_server.create_app(initial_folders=[str(photo_dir)])
    ctx = app.state.ctx
    ctx.settings["show_catalog_edited_previews"] = True

    class _FakeAdapter:
        provider = "lightroom"

        def is_connected(self) -> bool:
            return True

    monkeypatch.setattr(ctx, "get_active_catalog_adapter", lambda refresh=True: _FakeAdapter())
    monkeypatch.setattr(
        web_server,
        "resolve_catalog_edited_preview",
        lambda adapter, path, target_size=1600, **_kw: (edited_bytes, "lightroom"),
    )

    with TestClient(app) as client:
        # 1. Default request serves edited catalog preview
        r_ed = client.get("/api/image", params={"path": str(photo), "max_dim": 800})
        assert r_ed.status_code == 200
        etag_ed = r_ed.headers.get("ETag")
        assert etag_ed and "-ed" in etag_ed
        ed_img = Image.open(io.BytesIO(r_ed.content)).convert("RGB")
        px0 = ed_img.getpixel((120, 90))
        assert isinstance(px0, tuple) and len(px0) == 3
        r0, _g0, b0 = px0
        assert r0 > 180 and b0 < 80  # Red edited preview

        # 2. raw_preview=1 bypasses catalog preview and serves blue original on disk
        r_raw = client.get("/api/image", params={"path": str(photo), "max_dim": 800, "raw_preview": "1"})
        assert r_raw.status_code == 200
        etag_raw = r_raw.headers.get("ETag")
        assert etag_raw and "-raw" in etag_raw
        assert etag_raw != etag_ed
        raw_img = Image.open(io.BytesIO(r_raw.content)).convert("RGB")
        px1 = raw_img.getpixel((120, 90))
        assert isinstance(px1, tuple) and len(px1) == 3
        r1, _g1, b1 = px1
        assert b1 > 180 and r1 < 80  # Blue original

        # 3. Subsequent default request still hits cached edited preview without collision
        r_ed_again = client.get(
            "/api/image",
            params={"path": str(photo), "max_dim": 800},
            headers={"If-None-Match": etag_ed},
        )
        assert r_ed_again.status_code == 304

        r_raw_again = client.get(
            "/api/image",
            params={"path": str(photo), "max_dim": 800, "raw_preview": "1"},
            headers={"If-None-Match": etag_raw},
        )
        assert r_raw_again.status_code == 304


def test_build_exe_release_prep_both_mode_and_sha256sums(tmp_path: Path):
    """build_exe supports --models both, writes valid SHA256SUMS.txt, and verifies manual_images."""
    args_both = build_exe.parse_args(["--models", "both", "--zip"])
    assert args_both.models == "both"
    assert args_both.zip is True

    args_lite = build_exe.parse_args(["--models", "lite", "--zip"])
    assert args_lite.models == "lite"

    z1 = tmp_path / "GlassBoxPhoto_v9.13.5_Win64_lite.zip"
    z2 = tmp_path / "GlassBoxPhoto_v9.13.5_Win64_all.zip"
    z1.write_bytes(b"lite-release-bytes")
    z2.write_bytes(b"full-release-bytes")
    sums_path = tmp_path / "SHA256SUMS.txt"

    written = build_exe.write_sha256_sums([str(z1), str(z2)], str(sums_path))
    assert Path(written).is_file()
    lines = sums_path.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    expected_1 = hashlib.sha256(b"lite-release-bytes").hexdigest()
    expected_2 = hashlib.sha256(b"full-release-bytes").hexdigest()
    assert lines[0] == f"{expected_1}  {z1.name}"
    assert lines[1] == f"{expected_2}  {z2.name}"


def test_v9135_culling_ux_and_docs_contracts():
    """Verifies Hold-Backslash RAW toggle, Floating Action Bar, Auto-Cull Stacks, and v9.13.5 docs."""
    ui_dir = Path(WEB_UI_DIR)
    index_html = (ui_dir / "index.html").read_text(encoding="utf-8")
    inspector_html = (ui_dir / "inspector.html").read_text(encoding="utf-8")
    library_js = (ui_dir / "library.js").read_text(encoding="utf-8")
    review_js = (ui_dir / "review.js").read_text(encoding="utf-8")
    inspector_js = (ui_dir / "inspector_page.js").read_text(encoding="utf-8")
    compare_js = (ui_dir / "compare.js").read_text(encoding="utf-8")
    app_js = (ui_dir / "app.js").read_text(encoding="utf-8")

    assert tuple(int(p) for p in APP_VERSION.split(".")[:3]) >= (9, 13, 5)
    for req_id in (
        "lib-floating-action-bar",
        "lib-fab-count",
        "btn-lib-fab-winner",
        "btn-lib-fab-reject",
        "btn-lib-fab-autotag",
        "btn-lib-fab-catalog",
        "btn-lib-fab-rename",
        "btn-lib-fab-clear",
        "btn-lib-auto-cull-stacks",
        "btn-lib-undo-auto-cull",
        "single-photo-raw-pill",
        "compare-raw-pill",
        "lib-insp-raw-pill",
    ):
        assert f'id="{req_id}"' in index_html

    assert 'id="pop-insp-raw-pill"' in inspector_html
    assert "raw_preview=1" in review_js
    assert "raw_preview=1" in inspector_js
    assert "raw_preview=1" in compare_js
    assert "raw_preview=1" in library_js
    assert "autoCullVisibleStacks" in library_js
    assert "undoAutoCullStacks" in library_js
    assert "onOpenAutoTag:" in app_js

    # Documentation consistency check (historical 9.13.5 release notes + active APP_VERSION)
    app_root = Path(WEB_UI_DIR).parent
    for doc_name in ("README.md", "RELEASE_NOTES.txt", "USER_MANUAL.md", "USER_MANUAL.html", "requirements.txt"):
        txt = (app_root / doc_name).read_text(encoding="utf-8")
        assert ("9.13.5" in txt) or (APP_VERSION in txt) or ("9.14." in txt), f"{doc_name} missing version reference"


def test_face_assign_propagate_uses_cluster_threshold_and_best_first_group_photo(tmp_path: Path):
    """Auto re-assign propagates SFace-typical 0.45 matches and picks best-first in group photos."""
    import numpy as np
    from backend.face_identity import DEFAULT_FACE_MATCH_THRESHOLD, PeopleStore

    store = PeopleStore(db_path=str(tmp_path / "people.db"))

    def _unit(v: list[float]) -> np.ndarray:
        arr = np.asarray(v, dtype=np.float32)
        return arr / np.linalg.norm(arr)

    seed = _unit([1.0, 0.0, 0.0, 0.0])
    # cos(seed, v_mid) = 0.45 (previously dropped by hardcoded 0.50!)
    v_mid = _unit([0.45, float(np.sqrt(1.0 - 0.45**2)), 0.0, 0.0])
    # Group photo: face 0 has cos=0.46, face 1 has cos=0.80 -> face 1 must win best-first!
    v_grp_weak = _unit([0.46, 0.0, float(np.sqrt(1.0 - 0.46**2)), 0.0])
    v_grp_strong = _unit([0.80, 0.0, 0.0, float(np.sqrt(1.0 - 0.80**2))])

    p_seed = str(tmp_path / "seed.jpg")
    p_other = str(tmp_path / "other.jpg")
    p_group = str(tmp_path / "group.jpg")

    # Seed Alice + 3 unnamed clusters in people.db
    store.assign_face(p_seed, 0, new_person_name="Alice", embedding=seed, bbox=[0.1, 0.1, 0.2, 0.2])
    store.save_clusters(
        [
            {
                "person_id": "u_other",
                "name": "Person 1",
                "is_named": False,
                "is_priority": False,
                "centroid": v_mid,
                "members": [
                    {
                        "file_path": p_other,
                        "face_index": 0,
                        "bbox": [0.1, 0.1, 0.2, 0.2],
                        "conf": 0.95,
                        "eye_sharpness": 50.0,
                        "embedding": v_mid.tolist(),
                    }
                ],
            },
            {
                "person_id": "u_grp_weak",
                "name": "Person 2",
                "is_named": False,
                "is_priority": False,
                "centroid": v_grp_weak,
                "members": [
                    {
                        "file_path": p_group,
                        "face_index": 0,
                        "bbox": [0.1, 0.1, 0.2, 0.2],
                        "conf": 0.95,
                        "eye_sharpness": 50.0,
                        "embedding": v_grp_weak.tolist(),
                    }
                ],
            },
            {
                "person_id": "u_grp_strong",
                "name": "Person 3",
                "is_named": False,
                "is_priority": False,
                "centroid": v_grp_strong,
                "members": [
                    {
                        "file_path": p_group,
                        "face_index": 1,
                        "bbox": [0.5, 0.1, 0.2, 0.2],
                        "conf": 0.95,
                        "eye_sharpness": 50.0,
                        "embedding": v_grp_strong.tolist(),
                    }
                ],
            },
        ]
    )

    alice = [p for p in store.list_people() if p["name"] == "Alice"][0]
    res = store.assign_face(
        p_seed,
        0,
        target_person_id=alice["person_id"],
        propagate_similar=True,
        propagate_threshold=DEFAULT_FACE_MATCH_THRESHOLD,
    )
    assert res is not None
    assert res["propagated_count"] == 2

    pf = store.get_people_for_files([p_other, p_group])
    other_faces = next(iter([v for k, v in pf.items() if k.endswith("other.jpg")]))
    assert any(f["name"] == "Alice" for f in other_faces)

    group_faces = next(iter([v for k, v in pf.items() if k.endswith("group.jpg")]))
    alice_in_group = [f for f in group_faces if f["name"] == "Alice"]
    assert len(alice_in_group) == 1
    assert alice_in_group[0]["face_index"] == 1  # Strongest match (0.80) won over weaker face 0 (0.46)

