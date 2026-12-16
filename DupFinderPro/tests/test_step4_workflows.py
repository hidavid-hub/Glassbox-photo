"""Step 4 workflow & UX acceptance tests (offline, FastAPI TestClient + monkeypatching)."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from PIL import Image

import backend.vlm_copilot as vlm_mod
from backend.library_store import LibraryStore
from backend.library_sync import LibrarySyncWorker
from backend.xmp_writer import read_xmp_metadata, read_xmp_tags
from config import APP_VERSION
import web_api.server as srv


def _make_jpg(path: Path, color: tuple[int, int, int] = (90, 140, 200)) -> Path:
    img = Image.new("RGB", (128, 96), color)
    img.save(path, format="JPEG", quality=88)
    return path


def _create_test_client(store: LibraryStore | None = None, folders: list[str] | None = None) -> TestClient:
    app = srv.create_app()
    client = TestClient(app)
    ctx = app.state.ctx
    if store is not None:
        ctx._library_store = store
    if folders is not None:
        ctx.folders = list(folders)
    return client


# ---------------------------------------------------------------------------
# 4.1 — 1-Pass VLM Caption + Tags -> Atomic .xmp Enrich -> Single-Step Undo
# ---------------------------------------------------------------------------


def test_vlm_caption_with_tags_and_single_step_undo(tmp_path: Path, monkeypatch) -> None:
    allowed = tmp_path / "shoot"
    outside = tmp_path / "outside"
    allowed.mkdir()
    outside.mkdir()

    p_existing = _make_jpg(allowed / "existing_lake.jpg", (40, 110, 180))
    p_fresh = _make_jpg(allowed / "fresh_lake.jpg", (210, 130, 70))
    p_outside = _make_jpg(outside / "secret.jpg", (80, 80, 80))

    # Pre-existing .xmp sidecar with custom content to verify byte-exact undo restoration
    existing_xmp = Path(f"{p_existing}.xmp")
    orig_xmp_bytes = (
        b'<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
        b'<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        b'  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        b'    <rdf:Description rdf:about=""'
        b' xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
        b' xmlns:dc="http://purl.org/dc/elements/1.1/"'
        b' xmp:Rating="4">\n'
        b'      <dc:subject><rdf:Bag><rdf:li>archive</rdf:li></rdf:Bag></dc:subject>\n'
        b'    </rdf:Description>\n'
        b'  </rdf:RDF>\n'
        b'</x:xmpmeta>\n'
        b'<?xpacket end="w"?>'
    )
    existing_xmp.write_bytes(orig_xmp_bytes)
    fresh_xmp = Path(f"{p_fresh}.xmp")
    assert not fresh_xmp.exists()

    # Sync allowed folder into LibraryStore
    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(allowed))
    sync_stats = LibrarySyncWorker(store=store).sync()
    assert sync_stats["added"] == 2

    # Mock Ollama /api/chat response (no network)
    chat_payloads: list[dict[str, Any]] = []

    def fake_http_json(url: str, *, method: str = "GET", payload: dict[str, Any] | None = None, timeout: float = 5.0):
        if url.endswith("/api/chat"):
            chat_payloads.append(dict(payload or {}))
            return {
                "message": {
                    "role": "assistant",
                    "content": json.dumps(
                        {
                            "title": "Evening Light by the Lake",
                            "description": "Calm alpine lake at sunset.",
                            "tags": ["#Sunset", "lake", "...", "reflection", "Lake"],
                        }
                    ),
                },
                "eval_count": 32,
            }
        raise AssertionError(f"Unexpected HTTP request in offline test: {method} {url}")

    monkeypatch.setattr(vlm_mod, "_http_json_request", fake_http_json)

    with _create_test_client(store=store, folders=[str(allowed)]) as client:
        assert client.get("/api/version").json()["version"] == APP_VERSION

        # 1) Run 1-pass VLM caption with include_tags=True
        r_cap = client.post(
            "/api/vlm/caption",
            json={
                "paths": [str(p_existing), str(p_fresh)],
                "language": "en",
                "style": "concise",
                "include_tags": True,
                "provider": "ollama",
                "base_url": "http://127.0.0.1:11434",
                "model": "lfm3-vl:2b",
            },
        )
        assert r_cap.status_code == 200
        assert r_cap.json()["started"] is True

        deadline = time.monotonic() + 4.0
        job: dict[str, Any] = {}
        while time.monotonic() < deadline:
            job = client.get("/api/vlm/job/status").json()
            if not job.get("running"):
                break
            time.sleep(0.02)

        assert job.get("running") is False
        assert job.get("kind") == "caption"
        results = job.get("results") or []
        assert len(results) == 2
        for entry in results:
            assert entry["ok"] is True
            assert entry["title"] == "Evening Light by the Lake"
            assert entry["description"] == "Calm alpine lake at sunset."
            assert entry["tags"] == ["sunset", "lake", "reflection"]

        # 2) Path-scoping 403 guard on POST /api/xmp/enrich
        r_403 = client.post(
            "/api/xmp/enrich",
            json={
                "items": [
                    {
                        "path": str(p_outside),
                        "title": "Nope",
                        "description": "Blocked outside path",
                        "tags": ["blocked"],
                    }
                ]
            },
        )
        assert r_403.status_code == 403
        assert not Path(f"{p_outside}.xmp").exists()

        # 3) Atomic enrich for both existing & new sidecars
        enrich_items = [
            {
                "path": r["path"],
                "title": r["title"],
                "description": r["description"],
                "tags": r["tags"],
            }
            for r in results
        ]
        r_enrich = client.post("/api/xmp/enrich", json={"items": enrich_items})
        assert r_enrich.status_code == 200
        enrich_data = r_enrich.json()
        assert enrich_data["ok"] is True
        assert enrich_data["updated"] == 2
        assert enrich_data["can_undo"] is True

        # Verify both .xmp files contain dc:title, dc:description, and dc:subject tags
        for img_path, xmp_path in ((p_existing, existing_xmp), (p_fresh, fresh_xmp)):
            assert xmp_path.is_file()
            xml_text = xmp_path.read_text(encoding="utf-8")
            assert "dc:title" in xml_text
            assert "dc:description" in xml_text
            assert "dc:subject" in xml_text

            meta = read_xmp_metadata(str(img_path))
            assert meta["title"] == "Evening Light by the Lake"
            assert meta["description"] == "Calm alpine lake at sunset."

            tags = read_xmp_tags(str(img_path))
            for expected_tag in ("sunset", "lake", "reflection"):
                assert expected_tag in tags

        # Existing sidecar preserved prior rating & tag
        assert read_xmp_metadata(str(p_existing))["rating"] == 4
        assert "archive" in read_xmp_tags(str(p_existing))

        # Verify library.db mirrors xmp_title, xmp_description, and xmp_tags
        q_db = store.query_items(limit=10)
        assert q_db["total"] == 2
        for row in q_db["items"]:
            assert row["xmp_title"] == "Evening Light by the Lake"
            assert row["xmp_description"] == "Calm alpine lake at sunset."
            db_tags = row.get("xmp_tags") or []
            if isinstance(db_tags, str):
                db_tags = json.loads(db_tags)
            for expected_tag in ("sunset", "lake", "reflection"):
                assert expected_tag in db_tags

        # 4) Single-step undo restores exact pre-edit bytes and deletes newly created sidecar
        r_undo = client.post("/api/actions/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True
        assert existing_xmp.read_bytes() == orig_xmp_bytes
        assert not fresh_xmp.exists()


# ---------------------------------------------------------------------------
# 4.2 — Persisted VLM Benchmarks in settings.json & Cleanup on Delete
# ---------------------------------------------------------------------------


def test_vlm_benchmark_persists_in_settings_and_clears_on_delete(monkeypatch) -> None:
    bench_calls: list[str] = []
    deleted_models: list[str] = []

    def fake_benchmark(
        model: str = "qwen3-vl:2b",
        *,
        provider: str = "ollama",
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 90.0,
        call_fn=None,
    ) -> dict[str, Any]:
        bench_calls.append(model)
        return {
            "ok": True,
            "model": model,
            "provider": provider,
            "elapsed_sec": 0.89,
            "infer_sec": 0.86,
            "load_sec": 0.03,
            "tokens_per_sec": 30.6,
            "speed_tier": "fast",
            "sample_reply": "A red house",
            "error": "",
        }

    def fake_delete(model_name: str, base_url: str = "http://127.0.0.1:11434", timeout: float = 15.0) -> dict[str, Any]:
        deleted_models.append(model_name)
        return {"ok": True, "deleted": True, "model": model_name}

    def fake_probe(
        provider: str = "ollama",
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 2.5,
        force: bool = False,
    ) -> dict[str, Any]:
        return {
            "reachable": True,
            "provider": provider,
            "base_url": base_url,
            "installed_models": [{"name": "lfm3-vl:2b", "size_gb": 1.4, "modified_at": ""}],
            "catalog": [],
            "ollama_binary_found": True,
            "error": None,
        }

    monkeypatch.setattr(vlm_mod, "benchmark_local_vlm", fake_benchmark)
    monkeypatch.setattr(vlm_mod, "delete_local_ollama_model", fake_delete)
    monkeypatch.setattr(vlm_mod, "probe_local_vlm", fake_probe)

    settings_path = Path(srv.SETTINGS_FILE)

    # First app session: benchmark lfm3-vl:2b and verify persistence
    with _create_test_client() as client1:
        r_bench = client1.post(
            "/api/vlm/benchmark",
            json={"model": "lfm3-vl:2b", "provider": "ollama", "base_url": "http://127.0.0.1:11434"},
        )
        assert r_bench.status_code == 200
        assert r_bench.json()["ok"] is True
        assert bench_calls == ["lfm3-vl:2b"]

        r_st1 = client1.get("/api/vlm/status", params={"provider": "ollama", "base_url": "http://127.0.0.1:11434"})
        assert r_st1.status_code == 200
        benchmarks1 = r_st1.json().get("benchmarks") or {}
        assert "lfm3-vl:2b" in benchmarks1
        assert benchmarks1["lfm3-vl:2b"]["infer_sec"] == 0.86
        assert benchmarks1["lfm3-vl:2b"]["tokens_per_sec"] == 30.6

        assert settings_path.is_file()
        persisted = json.loads(settings_path.read_text(encoding="utf-8"))
        assert "lfm3-vl:2b" in (persisted.get("vlm_benchmarks") or {})
        assert persisted["vlm_benchmarks"]["lfm3-vl:2b"]["infer_sec"] == 0.86

    # Simulate full app restart by creating a brand-new FastAPI app / TestClient
    with _create_test_client() as client2:
        r_st2 = client2.get("/api/vlm/status", params={"provider": "ollama", "base_url": "http://127.0.0.1:11434"})
        assert r_st2.status_code == 200
        benchmarks2 = r_st2.json().get("benchmarks") or {}
        assert "lfm3-vl:2b" in benchmarks2
        assert benchmarks2["lfm3-vl:2b"]["infer_sec"] == 0.86
        assert benchmarks2["lfm3-vl:2b"]["speed_tier"] == "fast"

        # Delete model -> benchmark entry is cleared from both /api/vlm/status and SETTINGS_FILE
        r_del = client2.post(
            "/api/vlm/models/delete",
            json={"model": "lfm3-vl:2b", "base_url": "http://127.0.0.1:11434"},
        )
        assert r_del.status_code == 200
        assert deleted_models == ["lfm3-vl:2b"]

        r_st3 = client2.get("/api/vlm/status", params={"provider": "ollama", "base_url": "http://127.0.0.1:11434"})
        assert r_st3.status_code == 200
        assert "lfm3-vl:2b" not in (r_st3.json().get("benchmarks") or {})

        persisted_after = json.loads(settings_path.read_text(encoding="utf-8"))
        assert "lfm3-vl:2b" not in (persisted_after.get("vlm_benchmarks") or {})


# ---------------------------------------------------------------------------
# 4.3 — ★ Winners Filter & Facet Counts in Library Mode
# ---------------------------------------------------------------------------


def test_library_query_winners_facet_filter(tmp_path: Path) -> None:
    shoot_dir = tmp_path / "winners_shoot"
    shoot_dir.mkdir()

    p_win1 = _make_jpg(shoot_dir / "win_alpha.jpg", (220, 80, 60))
    p_win2 = _make_jpg(shoot_dir / "win_beta.jpg", (60, 180, 100))
    p_lose = _make_jpg(shoot_dir / "lose_gamma.jpg", (90, 90, 190))

    store = LibraryStore(db_path=tmp_path / "library.db")
    store.add_root(str(shoot_dir))
    sync_stats = LibrarySyncWorker(store=store).sync()
    assert sync_stats["added"] == 3

    with _create_test_client(store=store, folders=[str(shoot_dir)]) as client:
        r_put = client.put(
            "/api/survey/marks",
            json={"winners": [str(p_win1), str(p_win2)], "losers": [str(p_lose)]},
        )
        assert r_put.status_code == 200
        assert r_put.json() == {"ok": True, "winners": 2, "losers": 1}

        # Query only winners
        r_q = client.get("/api/library/query", params={"survey_mark": "winner"})
        assert r_q.status_code == 200
        q_data = r_q.json()
        assert q_data["ok"] is True
        assert q_data["total"] == 2
        returned_paths = {os.path.normcase(it["path"]) for it in q_data["items"]}
        assert returned_paths == {os.path.normcase(str(p_win1)), os.path.normcase(str(p_win2))}

        # Query only losers
        r_ql = client.get("/api/library/query", params={"survey_mark": "loser"})
        assert r_ql.status_code == 200
        assert r_ql.json()["total"] == 1
        assert os.path.normcase(r_ql.json()["items"][0]["path"]) == os.path.normcase(str(p_lose))

        # Verify facets culling counts
        r_facets = client.get("/api/library/facets")
        assert r_facets.status_code == 200
        culling = (r_facets.json().get("facets") or {}).get("culling") or {}
        assert culling.get("winners_count") == 2
        assert culling.get("losers_count") == 1
