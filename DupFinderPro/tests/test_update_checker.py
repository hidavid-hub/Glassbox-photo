"""Tests for the manual, zero-telemetry GitHub Release Update Checker."""

from __future__ import annotations

from io import BytesIO
import json
import urllib.error
import urllib.request
import webbrowser

from fastapi.testclient import TestClient
import pytest

import backend.update_checker as update_checker
from backend.update_checker import (
    GITHUB_DEFAULT_RELEASE_URL,
    GITHUB_LATEST_RELEASE_API,
    GITHUB_RELEASES_HTML_PREFIX,
    check_github_latest_release,
    is_newer_version,
    open_release_url_in_browser,
    parse_semver_tuple,
    validate_release_url,
)
from config import APP_VERSION
from web_api.server import create_app


class _FakeHTTPResponse:
    def __init__(self, payload: dict | list | str):
        if isinstance(payload, str):
            raw = payload.encode("utf-8")
        else:
            raw = json.dumps(payload).encode("utf-8")
        self._buf = BytesIO(raw)

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


@pytest.fixture
def api_client():
    app = create_app()
    with TestClient(app) as client:
        yield client


class TestSemverParsingAndComparison:
    def test_parse_semver_tuple_valid(self):
        assert parse_semver_tuple("v9.13.0") == (9, 13, 0)
        assert parse_semver_tuple("V9.12.2") == (9, 12, 2)
        assert parse_semver_tuple("9.12.2") == (9, 12, 2)
        assert parse_semver_tuple("9.13") == (9, 13, 0)
        assert parse_semver_tuple("  v10.0.1-rc.1+build.42  ") == (10, 0, 1)

    @pytest.mark.parametrize(
        "bad_version",
        [
            "",
            "   ",
            "v",
            "9",
            "v9",
            "vv9.12.2",
            "9.x.0",
            "latest",
            None,
        ],
    )
    def test_parse_semver_tuple_invalid_raises(self, bad_version):
        with pytest.raises(ValueError):
            parse_semver_tuple(bad_version)  # type: ignore[arg-type]

    def test_is_newer_version_comparisons(self):
        assert is_newer_version("9.13.0", "9.12.2") is True
        assert is_newer_version("v9.12.2", "9.12.2") is False
        assert is_newer_version("9.12.1", "9.12.2") is False
        assert is_newer_version("v10.0.0", "9.99.9") is True
        assert is_newer_version("not-a-semver", "9.12.2") is False
        assert is_newer_version("9.13.0", "invalid") is False

    @pytest.mark.parametrize(
        "flags",
        [
            {"draft": True, "prerelease": False},
            {"draft": False, "prerelease": True},
            {"draft": True, "prerelease": True},
        ],
    )
    def test_draft_and_prerelease_are_ignored(self, monkeypatch, flags):
        def fake_urlopen(req, timeout=6.0):
            return _FakeHTTPResponse(
                {
                    "tag_name": "v99.0.0",
                    "name": "GlassBox Photo v99.0.0 Preview",
                    "published_at": "2026-12-18T09:00:00Z",
                    "html_url": "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v99.0.0",
                    **flags,
                }
            )

        monkeypatch.setattr(update_checker, "urlopen", fake_urlopen)
        res = check_github_latest_release(current_version="9.12.2")
        assert res["ok"] is True
        assert res["update_available"] is False
        assert res["latest_version"] == "99.0.0"


class TestValidateReleaseUrl:
    @pytest.mark.parametrize(
        "valid_url,expected",
        [
            (
                "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0",
                "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0",
            ),
            (
                "https://github.com/hidavid-hub/Glassbox-photo/releases/latest",
                "https://github.com/hidavid-hub/Glassbox-photo/releases/latest",
            ),
            (
                "  https://github.com/hidavid-hub/Glassbox-photo/releases  ",
                "https://github.com/hidavid-hub/Glassbox-photo/releases",
            ),
        ],
    )
    def test_accepts_valid_github_release_urls(self, valid_url, expected):
        assert validate_release_url(valid_url) == expected

    @pytest.mark.parametrize(
        "bad_url",
        [
            "",
            "http://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0",
            "file:///C:/Windows/System32/calc.exe",
            "javascript:alert(1)",
            "https://evil.com/hidavid-hub/Glassbox-photo/releases",
            "https://github.com/other/repo/releases",
            "https://github.com/hidavid-hub/Glassbox-photo/releases-evil",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/../../other/repo",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0\n",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0\r\nhttps://evil.com",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0\tfoo",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0 --flag",
            'https://github.com/hidavid-hub/Glassbox-photo/releases/tag/"v9.13.0"',
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/'v9.13.0'",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/`whoami`",
        ],
    )
    def test_rejects_malicious_or_malformed_urls(self, bad_url):
        with pytest.raises(ValueError):
            validate_release_url(bad_url)


class TestSystemUpdateEndpoints:
    def test_never_auto_checks_on_startup_or_bootstrap(self, monkeypatch):
        calls = []

        def forbidden_urlopen(*args, **kwargs):
            calls.append((args, kwargs))
            raise AssertionError("urlopen must never be called automatically")

        monkeypatch.setattr(update_checker, "urlopen", forbidden_urlopen)
        monkeypatch.setattr(urllib.request, "urlopen", forbidden_urlopen)

        app = create_app()
        with TestClient(app) as client:
            assert client.get("/api/version").status_code == 200
            assert client.get("/api/bootstrap").status_code == 200
        assert calls == []

    def test_update_check_case_a_newer_version_and_zero_telemetry_headers(
        self, api_client, monkeypatch
    ):
        captured: dict = {}

        def fake_urlopen(req, timeout=6.0):
            captured["url"] = req.full_url
            captured["method"] = req.get_method()
            captured["headers"] = {k.lower(): v for k, v in req.header_items()}
            captured["timeout"] = timeout
            return _FakeHTTPResponse(
                {
                    "tag_name": "v9.99.0",
                    "name": "GlassBox Photo v9.99.0",
                    "published_at": "2026-12-18T10:00:00Z",
                    "html_url": "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.99.0",
                    "draft": False,
                    "prerelease": False,
                }
            )

        monkeypatch.setattr(update_checker, "urlopen", fake_urlopen)
        resp = api_client.get("/api/system/update-check")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["current_version"] == APP_VERSION
        assert data["latest_version"] == "9.99.0"
        assert data["tag_name"] == "v9.99.0"
        assert data["update_available"] is True
        assert (
            data["release_url"]
            == "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.99.0"
        )
        assert data["published_at"] == "2026-12-18T10:00:00Z"
        assert data["release_name"] == "GlassBox Photo v9.99.0"
        assert data["error"] is None

        # Verify strict zero-telemetry headers
        assert captured["url"] == GITHUB_LATEST_RELEASE_API
        assert captured["method"] == "GET"
        assert captured["headers"] == {
            "accept": "application/vnd.github+json",
            "user-agent": f"GlassBoxPhoto/{APP_VERSION}",
        }

    def test_update_check_case_b_same_version(self, api_client, monkeypatch):
        def fake_urlopen(req, timeout=6.0):
            return _FakeHTTPResponse(
                {
                    "tag_name": f"v{APP_VERSION}",
                    "name": f"GlassBox Photo v{APP_VERSION}",
                    "published_at": "2026-12-01T08:00:00Z",
                    "html_url": f"https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v{APP_VERSION}",
                    "draft": False,
                    "prerelease": False,
                }
            )

        monkeypatch.setattr(update_checker, "urlopen", fake_urlopen)
        resp = api_client.get("/api/system/update-check")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["current_version"] == APP_VERSION
        assert data["latest_version"] == APP_VERSION
        assert data["update_available"] is False
        assert data["error"] is None

    def test_update_check_case_c_offline_url_error(self, api_client, monkeypatch):
        def fake_urlopen(req, timeout=6.0):
            raise urllib.error.URLError("Name or service not known")

        monkeypatch.setattr(update_checker, "urlopen", fake_urlopen)
        resp = api_client.get("/api/system/update-check")
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is False
        assert data["current_version"] == APP_VERSION
        assert data["latest_version"] is None
        assert data["tag_name"] is None
        assert data["update_available"] is False
        assert data["release_url"] == GITHUB_RELEASES_HTML_PREFIX
        assert data["error"] is not None and "offline" in data["error"].lower()

    def test_update_check_http_404_and_untrusted_html_url_fallback(
        self, api_client, monkeypatch
    ):
        def fake_404(req, timeout=6.0):
            raise urllib.error.HTTPError(
                GITHUB_LATEST_RELEASE_API, 404, "Not Found", hdrs=None, fp=None
            )

        monkeypatch.setattr(update_checker, "urlopen", fake_404)
        r404 = api_client.get("/api/system/update-check")
        assert r404.status_code == 200
        d404 = r404.json()
        assert d404["ok"] is False
        assert d404["update_available"] is False
        assert "404" in (d404["error"] or "")

        def fake_bad_html_url(req, timeout=6.0):
            return _FakeHTTPResponse(
                {
                    "tag_name": "v9.99.0",
                    "html_url": "https://evil.example/download.exe",
                    "draft": False,
                    "prerelease": False,
                }
            )

        monkeypatch.setattr(update_checker, "urlopen", fake_bad_html_url)
        r_fallback = api_client.get("/api/system/update-check")
        assert r_fallback.status_code == 200
        assert r_fallback.json()["release_url"] == GITHUB_DEFAULT_RELEASE_URL

    def test_open_release_url_valid_and_default(self, api_client, monkeypatch):
        opened: list[tuple[str, int]] = []

        def fake_open(url: str, new: int = 0, autoraise: bool = True) -> bool:
            opened.append((url, new))
            return True

        monkeypatch.setattr(webbrowser, "open", fake_open)

        target = "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v9.13.0"
        resp = api_client.post("/api/system/open-release-url", json={"url": target})
        assert resp.status_code == 200
        assert resp.json() == {"ok": True, "url": target}
        assert opened == [(target, 2)]

        # Empty/default payload opens GITHUB_DEFAULT_RELEASE_URL
        opened.clear()
        resp_default = api_client.post("/api/system/open-release-url", json={})
        assert resp_default.status_code == 200
        assert resp_default.json() == {"ok": True, "url": GITHUB_DEFAULT_RELEASE_URL}
        assert opened == [(GITHUB_DEFAULT_RELEASE_URL, 2)]

    @pytest.mark.parametrize(
        "malicious_url",
        [
            "https://evil.example/phish",
            "javascript:alert(1)",
            "file:///C:/Windows/win.ini",
            "https://github.com/other/repo/releases/tag/v1.0.0",
            "https://github.com/hidavid-hub/Glassbox-photo/releases/tag/v1.0.0\n",
        ],
    )
    def test_open_release_url_blocks_malicious_urls(
        self, api_client, monkeypatch, malicious_url
    ):
        opened: list[str] = []
        monkeypatch.setattr(
            webbrowser, "open", lambda url, new=0, autoraise=True: opened.append(url)
        )

        resp = api_client.post(
            "/api/system/open-release-url",
            json={"url": malicious_url},
        )
        assert resp.status_code == 400
        assert opened == []
        with pytest.raises(ValueError):
            open_release_url_in_browser(malicious_url)
