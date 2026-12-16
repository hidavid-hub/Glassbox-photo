"""Offline automated tests for DupFinder Pro v9.7.0 Local VLM Co-Pilot & LLM Manager."""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.library_store import LibraryStore
from backend.vlm_copilot import (
    CURATED_VLM_MODELS,
    compare_photos_vlm,
    probe_local_vlm,
    validate_loopback_base_url,
    validate_vlm_model_name,
)


def _make_jpg(path: Path, color: tuple[int, int, int]) -> Path:
    img = Image.new("RGB", (160, 120), color)
    img.save(path, format="JPEG", quality=85)
    return path


class _MockVlmState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.installed_ollama: list[str] = ["qwen2.5vl:3b"]
        self.installed_openai: list[str] = ["qwen2.5-vl-3b-instruct"]
        self.slow_pull: bool = False
        self.slow_chat_sec: float = 0.0
        self.chat_calls: int = 0


@pytest.fixture()
def mock_vlm_server():
    """Spins up a local 127.0.0.1 ThreadingHTTPServer mocking Ollama + OpenAI-compat endpoints."""
    state = _MockVlmState()

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8", errors="replace"))
                return data if isinstance(data, dict) else {}
            except ValueError:
                return {}

        def _send_json(self, code: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path.startswith("/api/tags"):
                with state.lock:
                    models = [
                        {"name": m, "size": 3_400_000_000, "modified_at": "2026-01-01T00:00:00Z"}
                        for m in state.installed_ollama
                    ]
                self._send_json(200, {"models": models})
                return
            if self.path.startswith("/v1/models"):
                with state.lock:
                    data = [{"id": m, "object": "model"} for m in state.installed_openai]
                self._send_json(200, {"object": "list", "data": data})
                return
            self._send_json(404, {"error": "not found"})

        def do_DELETE(self) -> None:
            if self.path.startswith("/api/delete"):
                body = self._read_json()
                name = str(body.get("name") or "").strip()
                with state.lock:
                    state.installed_ollama = [m for m in state.installed_ollama if m != name]
                self._send_json(200, {"status": "success"})
                return
            self._send_json(404, {"error": "not found"})

        def do_POST(self) -> None:
            body = self._read_json()

            if self.path.startswith("/api/pull"):
                model_name = str(body.get("name") or "gemma3:4b")
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                chunks = [
                    {"status": "pulling manifest"},
                    {"status": "downloading", "completed": 500, "total": 1000},
                    {"status": "downloading", "completed": 1000, "total": 1000},
                    {"status": "success"},
                ]
                try:
                    for ch in chunks:
                        if state.slow_pull:
                            time.sleep(0.25)
                        self.wfile.write((json.dumps(ch) + "\n").encode("utf-8"))
                        self.wfile.flush()
                    with state.lock:
                        if model_name not in state.installed_ollama:
                            state.installed_ollama.append(model_name)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    return
                return

            if self.path.startswith("/api/chat"):
                with state.lock:
                    state.chat_calls += 1
                    delay = state.slow_chat_sec
                if delay > 0:
                    time.sleep(delay)
                msgs = body.get("messages") or []
                prompt_text = str(msgs[0].get("content") or "") if msgs else ""
                reply_json = _build_mock_reply(prompt_text)
                self._send_json(200, {"message": {"role": "assistant", "content": reply_json}})
                return

            if self.path.startswith("/v1/chat/completions"):
                with state.lock:
                    state.chat_calls += 1
                msgs = body.get("messages") or []
                prompt_text = ""
                if msgs and isinstance(msgs[0].get("content"), list):
                    for blk in msgs[0]["content"]:
                        if isinstance(blk, dict) and blk.get("type") == "text":
                            prompt_text = str(blk.get("text") or "")
                            break
                reply_json = _build_mock_reply(prompt_text)
                self._send_json(
                    200,
                    {"choices": [{"message": {"role": "assistant", "content": reply_json}}]},
                )
                return

            self._send_json(404, {"error": "not found"})

    def _build_mock_reply(prompt_text: str) -> str:
        low = prompt_text.lower()
        if "winner_index" in low:
            return json.dumps(
                {
                    "winner_index": 2,
                    "ranking": [2, 1],
                    "summary": "Photo 2 has cleaner composition and sharper subject focus.",
                    "reasons": [
                        {"index": 2, "score": 93, "note": "Crisp eyes and balanced lighting"},
                        {"index": 1, "score": 74, "note": "Slightly softer background separation"},
                    ],
                }
            )
        if "dc:title" in low or "dc:description" in low:
            return json.dumps(
                {
                    "title": "Golden Hour Portrait",
                    "description": "Warm sunset light illuminating the subject outdoors.",
                }
            )
        return json.dumps(
            {
                "match": True,
                "confidence": 0.88,
                "reason": "Subject clearly matches the requested visual criteria.",
            }
        )

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}", state
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 1. Strict Loopback SSRF Lock
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "good_url",
    [
        "http://127.0.0.1:11434",
        "http://localhost:8080/v1",
        "http://[::1]:11434",
    ],
)
def test_validate_loopback_base_url_accepts_loopback(good_url: str):
    assert validate_loopback_base_url(good_url) == good_url.rstrip("/")


@pytest.mark.parametrize(
    "bad_url",
    [
        "https://api.openai.com/v1",
        "http://192.168.1.50:11434",
        "http://10.0.0.1:11434",
        "file:///etc/passwd",
        "http://user:pass@127.0.0.1:11434",
        "http://127.0.0.1.evil.com:11434",
    ],
)
def test_validate_loopback_base_url_rejects_non_loopback(bad_url: str):
    with pytest.raises(ValueError):
        validate_loopback_base_url(bad_url)


# ---------------------------------------------------------------------------
# 2. Model Name Validation & Curated Catalog
# ---------------------------------------------------------------------------


def test_model_name_validation_and_curated_catalog():
    assert validate_vlm_model_name("qwen2.5vl:3b") == "qwen2.5vl:3b"
    assert validate_vlm_model_name("gemma3:4b") == "gemma3:4b"

    for bad in ("qwen; rm -rf", "../evil", "", "   ", "model with spaces", "$(whoami)"):
        with pytest.raises(ValueError):
            validate_vlm_model_name(bad)

    assert len(CURATED_VLM_MODELS) == 10
    ids = {m["id"] for m in CURATED_VLM_MODELS}
    assert "qwen3.5:0.8b" in ids
    assert "lfm3-vl:2b" in ids
    assert "qwen2.5vl:3b" in ids
    assert "gemma3:4b" in ids


# ---------------------------------------------------------------------------
# 3. Probe, Streaming Pull + Cancel & Delete (Mock Ollama)
# ---------------------------------------------------------------------------


def test_vlm_probe_pull_cancel_and_delete(mock_vlm_server):
    import web_api.server as srv

    base_url, state = mock_vlm_server
    client = TestClient(srv.create_app())

    # Probe via GET /api/vlm/status
    r_st = client.get("/api/vlm/status", params={"provider": "ollama", "base_url": base_url})
    assert r_st.status_code == 200
    d_st = r_st.json()
    assert d_st["ok"] is True
    assert d_st["reachable"] is True
    qwen_entry = next(c for c in d_st["catalog"] if c["id"] == "qwen2.5vl:3b")
    assert qwen_entry["installed"] is True

    # Streaming pull to completion (pct=100, done=True)
    r_pull = client.post(
        "/api/vlm/models/pull",
        json={"model": "gemma3:4b", "base_url": base_url},
    )
    assert r_pull.status_code == 200
    deadline = time.monotonic() + 5.0
    final_pull = {}
    while time.monotonic() < deadline:
        final_pull = client.get("/api/vlm/models/pull/status").json()
        if not final_pull.get("running"):
            break
        time.sleep(0.05)
    assert final_pull["done"] is True
    assert final_pull["pct"] == 100.0
    assert "gemma3:4b" in state.installed_ollama

    # Slow streaming pull + cancel
    state.slow_pull = True
    r_pull2 = client.post(
        "/api/vlm/models/pull",
        json={"model": "llava:7b", "base_url": base_url},
    )
    assert r_pull2.status_code == 200
    time.sleep(0.1)
    r_cancel = client.post("/api/vlm/models/pull/cancel")
    assert r_cancel.status_code == 200
    deadline = time.monotonic() + 5.0
    cancel_st = {}
    while time.monotonic() < deadline:
        cancel_st = client.get("/api/vlm/models/pull/status").json()
        if not cancel_st.get("running"):
            break
        time.sleep(0.05)
    assert cancel_st["cancelled"] is True
    state.slow_pull = False

    # Delete model cleanly
    r_del = client.post(
        "/api/vlm/models/delete",
        json={"model": "gemma3:4b", "base_url": base_url},
    )
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert "gemma3:4b" not in state.installed_ollama


# ---------------------------------------------------------------------------
# 4. OpenAI-Compatible Provider (llama.cpp / LM Studio)
# ---------------------------------------------------------------------------


def test_openai_compat_probe_and_compare(mock_vlm_server, tmp_path: Path):
    base_url, _ = mock_vlm_server
    probe = probe_local_vlm(provider="openai_compat", base_url=f"{base_url}/v1")
    assert probe["reachable"] is True
    assert any(m["name"] == "qwen2.5-vl-3b-instruct" for m in probe["installed_models"])

    p1 = _make_jpg(tmp_path / "a.jpg", (220, 100, 60))
    p2 = _make_jpg(tmp_path / "b.jpg", (60, 140, 220))
    res = compare_photos_vlm(
        [str(p1), str(p2)],
        question="Which shot is cleaner?",
        provider="openai_compat",
        base_url=f"{base_url}/v1",
        model="qwen2.5-vl-3b-instruct",
    )
    assert res["ok"] is True
    assert res["winner_index"] == 2
    assert res["winner_path"] == str(p2)
    assert len(res["ranking"]) == 2
    assert all("score" in r and "note" in r for r in res["ranking"])


# ---------------------------------------------------------------------------
# 5. All 3 Glass-Box Workflows via FastAPI TestClient (+ 403 & Cancellation)
# ---------------------------------------------------------------------------


def test_vlm_api_compare_caption_filter_403_and_cancel(mock_vlm_server, tmp_path: Path, monkeypatch):
    import web_api.server as srv

    base_url, state = mock_vlm_server
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    p1 = _make_jpg(allowed / "one.jpg", (210, 120, 40))
    p2 = _make_jpg(allowed / "two.jpg", (40, 120, 210))
    p3 = _make_jpg(allowed / "three.jpg", (80, 190, 90))
    p_out = _make_jpg(outside / "secret.jpg", (100, 100, 100))

    store = LibraryStore(db_path=str(tmp_path / "lib.db"))
    store.add_root(str(allowed))

    app = srv.create_app()
    monkeypatch.setattr(srv.AppContext, "get_library_store", lambda self: store)
    client = TestClient(app)

    # 5a) Compare: 200 on allowed paths + 403 on out-of-scope
    r_cmp = client.post(
        "/api/vlm/compare",
        json={
            "paths": [str(p1), str(p2)],
            "question": "Which portrait is sharper?",
            "provider": "ollama",
            "base_url": base_url,
            "model": "qwen2.5vl:3b",
        },
    )
    assert r_cmp.status_code == 200
    d_cmp = r_cmp.json()
    assert d_cmp["winner_index"] == 2
    assert d_cmp["winner_path"] == str(p2)
    assert len(d_cmp["ranking"]) == 2
    assert all(isinstance(x["score"], int) and isinstance(x["note"], str) for x in d_cmp["ranking"])

    r_cmp_403 = client.post(
        "/api/vlm/compare",
        json={"paths": [str(p1), str(p_out)], "base_url": base_url},
    )
    assert r_cmp_403.status_code == 403

    # 5b) Caption: 403 out-of-scope + 200 job polling
    r_cap_403 = client.post(
        "/api/vlm/caption",
        json={"paths": [str(p_out)], "base_url": base_url},
    )
    assert r_cap_403.status_code == 403

    r_cap = client.post(
        "/api/vlm/caption",
        json={
            "paths": [str(p1), str(p2)],
            "language": "en",
            "style": "concise",
            "base_url": base_url,
            "model": "qwen2.5vl:3b",
        },
    )
    assert r_cap.status_code == 200
    deadline = time.monotonic() + 5.0
    cap_job = {}
    while time.monotonic() < deadline:
        cap_job = client.get("/api/vlm/job/status").json()
        if not cap_job.get("running"):
            break
        time.sleep(0.05)
    assert cap_job["kind"] == "caption"
    assert len(cap_job["results"]) == 2
    assert all(r["title"] == "Golden Hour Portrait" and r["description"] for r in cap_job["results"])

    # 5c) Filter: 200 job polling
    r_flt = client.post(
        "/api/vlm/filter",
        json={
            "paths": [str(p1), str(p2)],
            "condition": "person smiling outdoors",
            "base_url": base_url,
            "model": "qwen2.5vl:3b",
        },
    )
    assert r_flt.status_code == 200
    deadline = time.monotonic() + 5.0
    flt_job = {}
    while time.monotonic() < deadline:
        flt_job = client.get("/api/vlm/job/status").json()
        if not flt_job.get("running"):
            break
        time.sleep(0.05)
    assert flt_job["kind"] == "filter"
    assert len(flt_job["results"]) == 2
    assert all(
        r["match"] is True and 0.0 <= float(r["confidence"]) <= 1.0 and r["reason"]
        for r in flt_job["results"]
    )

    # 5d) Filter cancellation + /api/jobs/status reporting
    state.slow_chat_sec = 0.25
    r_flt2 = client.post(
        "/api/vlm/filter",
        json={
            "paths": [str(p1), str(p2), str(p3)],
            "condition": "sunset",
            "base_url": base_url,
            "model": "qwen2.5vl:3b",
        },
    )
    assert r_flt2.status_code == 200
    time.sleep(0.08)

    r_jobs = client.get("/api/jobs/status")
    assert r_jobs.status_code == 200
    jobs_list = r_jobs.json().get("jobs") or []
    assert any(j.get("cancel_url") == "/api/vlm/job/cancel" for j in jobs_list)

    r_can = client.post("/api/vlm/job/cancel")
    assert r_can.status_code == 200
    deadline = time.monotonic() + 5.0
    can_job = {}
    while time.monotonic() < deadline:
        can_job = client.get("/api/vlm/job/status").json()
        if not can_job.get("running"):
            break
        time.sleep(0.05)
    assert can_job["cancelled"] is True
    state.slow_chat_sec = 0.0


# ---------------------------------------------------------------------------
# 6. Settings Validation & Capabilities
# ---------------------------------------------------------------------------


def test_settings_vlm_url_validation_and_capabilities(tmp_path: Path, monkeypatch):
    import web_api.server as srv

    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    client = TestClient(srv.create_app())

    r_cap = client.get("/api/capabilities")
    assert r_cap.status_code == 200
    caps = r_cap.json()
    assert caps["vlm_copilot"] is True
    assert caps["optical_lab"] is True

    r_bad = client.patch("/api/settings", json={"vlm_base_url": "https://api.openai.com/v1"})
    assert r_bad.status_code == 400

    r_good = client.patch("/api/settings", json={"vlm_base_url": "http://127.0.0.1:11434"})
    assert r_good.status_code == 200


# ---------------------------------------------------------------------------
# 7. Frontend Hygiene Check (web_ui/vlm.js)
# ---------------------------------------------------------------------------


def test_vlm_js_frontend_hygiene():
    vlm_js = Path(__file__).resolve().parent.parent / "web_ui" / "vlm.js"
    assert vlm_js.is_file()
    text = vlm_js.read_text(encoding="utf-8")
    assert not re.search(r"""\bon(?:click|error|change)\s*=\s*["']""", text, re.IGNORECASE)
    assert not re.search(r"\bwindow\.(?:alert|confirm|prompt)\s*\(", text)
    assert "data-vlm-toggle-winner" in text
    assert 'id="btn-vlm-save-winners"' in text
    assert 'id="btn-vlm-save-winners-xmp"' in text


def test_ollama_winget_progress_parser_and_status_routes():
    from backend.vlm_copilot import _parse_winget_progress_line
    import web_api.server as srv

    p1 = _parse_winget_progress_line("  ███████░░░░  355 MB / 710 MB  ")
    assert p1["stage"] == "downloading"
    assert p1["indeterminate"] is False
    assert 40.0 <= p1["pct"] <= 50.0
    assert "355 MB / 710 MB" in p1["message"]

    p2 = _parse_winget_progress_line("Successfully verified installer hash")
    assert p2["stage"] == "verifying"
    assert p2["pct"] == 86.0

    p3 = _parse_winget_progress_line("Starting package install...")
    assert p3["stage"] == "installing"
    assert p3["pct"] == 90.0

    p4 = _parse_winget_progress_line("Erfolgreich installiert")
    assert p4["stage"] == "starting"
    assert p4["pct"] == 96.0

    client = TestClient(srv.create_app())
    r_st = client.get("/api/vlm/ollama/install/status")
    assert r_st.status_code == 200
    body = r_st.json()
    assert body["ok"] is True
    assert body["running"] is False
    assert "fallback_url" in body

    r_can = client.post("/api/vlm/ollama/install/cancel")
    assert r_can.status_code == 200
    assert r_can.json()["ok"] is True


def test_vlm_benchmark_endpoint_and_caption_placeholder_guard(mock_vlm_server, tmp_path: Path, monkeypatch):
    from backend.vlm_copilot import benchmark_local_vlm, caption_photos_vlm
    import web_api.server as srv

    base_url, _state = mock_vlm_server
    monkeypatch.setattr(srv, "SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setattr(srv, "PEOPLE_DB", str(tmp_path / "people.db"))

    # 1) Direct benchmark helper against mock local Ollama server
    res = benchmark_local_vlm("qwen3-vl:2b", provider="ollama", base_url=base_url, timeout=10.0)
    assert res["ok"] is True
    assert res["model"] == "qwen3-vl:2b"
    assert res["elapsed_sec"] > 0
    assert res["infer_sec"] > 0
    assert res["speed_tier"] in ("fast", "medium", "slow")
    assert isinstance(res["sample_reply"], str) and len(res["sample_reply"]) > 0

    # 2) SSRF rejection on /api/vlm/benchmark + happy path
    client = TestClient(srv.create_app())
    r_ssrf = client.post(
        "/api/vlm/benchmark",
        json={"model": "qwen3-vl:2b", "base_url": "https://example.com"},
    )
    assert r_ssrf.status_code == 400

    r_ok = client.post(
        "/api/vlm/benchmark",
        json={"model": "qwen3-vl:2b", "provider": "ollama", "base_url": base_url},
    )
    assert r_ok.status_code == 200
    d = r_ok.json()
    assert d["ok"] is True
    assert d["model"] == "qwen3-vl:2b"

    # 3) Placeholder "..." output from tiny VLMs is flagged cleanly instead of treated as a valid caption
    p = _make_jpg(tmp_path / "tiny_vlm.jpg", (180, 120, 90))
    cap_res = caption_photos_vlm(
        [str(p)],
        language="de",
        style="detailed",
        call_fn=lambda *a, **kw: '{"title": "...", "description": "..."}',
    )
    assert len(cap_res) == 1
    assert cap_res[0]["ok"] is False
    assert cap_res[0]["title"] == ""
    assert cap_res[0]["description"] == ""
    assert "placeholder" in cap_res[0]["error"].lower()


def test_toast_container_above_modal_backdrop():
    web_ui_dir = Path(__file__).resolve().parent.parent / "web_ui"
    css = "\n".join(p.read_text(encoding="utf-8") for p in sorted(web_ui_dir.glob("styles*.css")))
    m_toast = re.search(r"\.toast-container\s*\{[^}]*z-index\s*:\s*(\d+)", css, re.DOTALL)
    m_modal = re.search(r"\.modal-backdrop\s*\{[^}]*z-index\s*:\s*(\d+)", css, re.DOTALL)
    assert m_toast and m_modal
    assert int(m_toast.group(1)) > int(m_modal.group(1))


def test_ollama_always_sends_think_false_and_retries_without_on_400(monkeypatch):
    """Thinking models (LFM3, Qwen 3.x) return empty content unless `think: false` is sent.

    The flag must be sent for every model; an older Ollama that rejects it with HTTP 400
    gets exactly one retry without the field.
    """
    import io
    import urllib.error

    import backend.vlm_copilot as vc

    calls: list[dict] = []

    def fake_request(url, *, method="GET", payload=None, timeout=5.0):
        calls.append(dict(payload or {}))
        if len(calls) == 1 and fail_first["on"]:
            raise urllib.error.HTTPError(url, 400, "think not supported", {}, io.BytesIO(b"{}"))
        return {"message": {"role": "assistant", "content": "A red house."}, "eval_count": 4}

    monkeypatch.setattr(vc, "_http_json_request", fake_request)

    # 1) Any model name (not just a hardcoded list) gets think=False
    fail_first = {"on": False}
    out = vc.call_vlm_vision("describe", ["AAAA"], model="some-future-vlm:1b")
    assert out == "A red house."
    assert calls[0]["think"] is False

    # 2) HTTP 400 -> single retry without the field
    calls.clear()
    fail_first = {"on": True}
    out = vc.call_vlm_vision("describe", ["AAAA"], model="moondream:1.8b")
    assert out == "A red house."
    assert len(calls) == 2
    assert calls[0]["think"] is False
    assert "think" not in calls[1]
