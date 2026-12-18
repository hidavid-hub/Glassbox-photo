"""Manual, zero-telemetry on-demand GitHub Release Update Checker for GlassBox Photo."""

from __future__ import annotations

import json
from typing import Any, Optional
import urllib.error
from urllib.parse import urlparse
import urllib.request
import webbrowser

from config import APP_VERSION

GITHUB_LATEST_RELEASE_API = (
    "https://api.github.com/repos/hidavid-hub/Glassbox-photo/releases/latest"
)
GITHUB_RELEASES_HTML_PREFIX = (
    "https://github.com/hidavid-hub/Glassbox-photo/releases"
)
GITHUB_DEFAULT_RELEASE_URL = (
    "https://github.com/hidavid-hub/Glassbox-photo/releases/latest"
)

_EXPECTED_PATH_PREFIX = "/hidavid-hub/Glassbox-photo/releases"
_FORBIDDEN_URL_CHARS = ('"', "'", "`")

_ORIG_URLOPEN = urllib.request.urlopen
urlopen = _ORIG_URLOPEN


def parse_semver_tuple(version_str: str) -> tuple[int, int, int]:
    """Parses a semver string into a `(major, minor, patch)` integer tuple.

    Strips a leading `v`/`V` and optional pre-release (`-...`) or build (`+...`)
    suffixes. Raises `ValueError` if fewer than 2 numeric components are present.
    """
    if not isinstance(version_str, str):
        raise ValueError("Version must be a string.")
    cleaned = version_str.strip()
    if not cleaned:
        raise ValueError("Version string cannot be empty.")
    if cleaned[0] in ("v", "V"):
        cleaned = cleaned[1:]

    # Strip optional build metadata and pre-release suffixes
    core = cleaned.split("+", 1)[0].split("-", 1)[0]
    parts = core.split(".")
    if len(parts) < 2 or not all(p.isascii() and p.isdigit() for p in parts):
        raise ValueError(f"Invalid semantic version: {version_str!r}")

    major = int(parts[0])
    minor = int(parts[1])
    patch = int(parts[2]) if len(parts) >= 3 else 0
    return (major, minor, patch)


def is_newer_version(latest: str, current: str) -> bool:
    """Safely compares two semver strings; returns `False` on invalid tags."""
    try:
        return parse_semver_tuple(latest) > parse_semver_tuple(current)
    except (ValueError, TypeError):
        return False


def validate_release_url(url: str) -> str:
    """Strictly validates that `url` points to GlassBox Photo GitHub Releases over HTTPS.

    Prevents open-redirect and OS shell/URL injection attacks.
    Raises `ValueError` on any violation.
    """
    if not isinstance(url, str):
        raise ValueError("Release URL must be a string.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError("Release URL contains control characters.")

    cleaned = url.strip()
    if not cleaned:
        raise ValueError("Release URL cannot be empty.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError("Release URL must not contain whitespace.")
    if any(ch in _FORBIDDEN_URL_CHARS for ch in cleaned):
        raise ValueError("Release URL contains forbidden characters.")
    if not cleaned.startswith(GITHUB_RELEASES_HTML_PREFIX):
        raise ValueError(
            "Release URL must start with "
            f"{GITHUB_RELEASES_HTML_PREFIX!r}."
        )

    parsed = urlparse(cleaned)
    if parsed.scheme != "https" or parsed.netloc != "github.com":
        raise ValueError("Release URL must use https://github.com.")
    if not (
        parsed.path == _EXPECTED_PATH_PREFIX
        or parsed.path.startswith(f"{_EXPECTED_PATH_PREFIX}/")
    ):
        raise ValueError("Release URL path is outside the Glassbox-photo releases scope.")
    if ".." in parsed.path.split("/"):
        raise ValueError("Release URL must not contain path traversal segments.")

    return cleaned


def _build_error_payload(current_version: str, message: str) -> dict[str, Any]:
    return {
        "ok": False,
        "current_version": current_version,
        "latest_version": None,
        "tag_name": None,
        "update_available": False,
        "release_url": GITHUB_RELEASES_HTML_PREFIX,
        "published_at": "",
        "release_name": "",
        "error": message,
    }


def check_github_latest_release(
    current_version: str = APP_VERSION,
    timeout: float = 6.0,
) -> dict[str, Any]:
    """Queries GitHub Releases API once on user demand with zero telemetry.

    Never raises exceptions; network, HTTP, timeout, and parse errors return
    a structured `ok: False` dictionary.
    """
    req = urllib.request.Request(
        GITHUB_LATEST_RELEASE_API,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"GlassBoxPhoto/{current_version}",
        },
        method="GET",
    )

    opener = urlopen if urlopen is not _ORIG_URLOPEN else urllib.request.urlopen

    try:
        with opener(req, timeout=timeout) as resp:
            raw_bytes = resp.read(256 * 1024)

        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            raise ValueError("Unexpected JSON structure from GitHub API.")

        tag_raw = payload.get("tag_name")
        tag_name = str(tag_raw).strip() if isinstance(tag_raw, str) else ""
        if not tag_name:
            raise ValueError("Missing tag_name in GitHub release metadata.")

        release_name = payload.get("name")
        published_at = payload.get("published_at")
        html_url = payload.get("html_url")
        draft = bool(payload.get("draft", False))
        prerelease = bool(payload.get("prerelease", False))

        safe_url = GITHUB_DEFAULT_RELEASE_URL
        if isinstance(html_url, str) and html_url.strip():
            try:
                safe_url = validate_release_url(html_url)
            except ValueError:
                safe_url = GITHUB_DEFAULT_RELEASE_URL

        latest_clean = tag_name[1:] if tag_name[:1] in ("v", "V") else tag_name
        update_available = (
            not draft
            and not prerelease
            and is_newer_version(tag_name, current_version)
        )

        return {
            "ok": True,
            "current_version": current_version,
            "latest_version": latest_clean,
            "tag_name": tag_name,
            "update_available": bool(update_available),
            "release_url": safe_url,
            "published_at": str(published_at or ""),
            "release_name": str(release_name or tag_name or ""),
            "error": None,
        }
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            msg = "GitHub API returned HTTP 404 (no public release yet)."
        elif exc.code in (403, 429):
            msg = f"GitHub API rate limit reached (HTTP {exc.code}). Please try again later."
        else:
            msg = f"GitHub API returned HTTP {exc.code}."
        return _build_error_payload(current_version, msg)
    except (urllib.error.URLError, TimeoutError, OSError):
        return _build_error_payload(
            current_version,
            "Could not reach GitHub Releases (offline or timeout).",
        )
    except ValueError:
        return _build_error_payload(
            current_version,
            "Received an invalid release response from GitHub.",
        )
    except Exception:
        return _build_error_payload(
            current_version,
            "Could not check GitHub Releases right now.",
        )


def open_release_url_in_browser(url: Optional[str] = None) -> str:
    """Validates and opens a GlassBox Photo GitHub Releases URL in a browser tab."""
    if url is not None and any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise ValueError("Release URL contains control characters.")
    target = (url or "").strip() or GITHUB_DEFAULT_RELEASE_URL
    clean_url = validate_release_url(target)
    webbrowser.open(clean_url, new=2)
    return clean_url
