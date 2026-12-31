"""v9.14.18: API error handling, no-stacktrace JSON 500s, and NUL-byte path validation tests."""

from __future__ import annotations

from fastapi.testclient import TestClient

from web_api.server import create_app


def test_unhandled_api_exception_returns_clean_json_500_without_stacktrace() -> None:
    """Unhandled exceptions in /api/* routes must return JSON 500 with security headers and zero stacktrace leaks."""
    app = create_app()

    @app.get("/api/_test_boom")
    def _boom() -> dict[str, str]:
        raise RuntimeError("SUPER_SECRET_INTERNAL_TRACE_12345")

    client = TestClient(app, raise_server_exceptions=False)
    res = client.get("/api/_test_boom")
    assert res.status_code == 500
    assert res.headers.get("content-type", "").startswith("application/json")
    assert res.headers.get("x-content-type-options") == "nosniff"
    assert res.headers.get("x-frame-options") == "DENY"
    body = res.json()
    assert body == {"detail": "Internal server error"}
    assert "SUPER_SECRET_INTERNAL_TRACE_12345" not in res.text
    assert "Traceback" not in res.text


def test_nul_byte_paths_are_rejected_cleanly_with_403() -> None:
    """Paths containing embedded NUL bytes must return 403 Forbidden rather than 500 ValueError."""
    app = create_app()
    client = TestClient(app, raise_server_exceptions=False)

    res = client.post("/api/actions/open", json={"path": "C:/photos/evil\x00.jpg", "target": "file"})
    assert res.status_code == 403
    assert "Access denied" in res.json().get("detail", "")
