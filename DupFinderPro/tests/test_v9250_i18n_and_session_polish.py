"""Tests for v9.25.0 — Zero-Build i18n Engine (EN/DE/FR) & Session Inspector Polish."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_i18n_engine_and_session_inspector_wrap_present() -> None:
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    styles_css = (REPO_ROOT / "web_ui" / "styles.css").read_text(encoding="utf-8")
    utils_js = (REPO_ROOT / "web_ui" / "utils.js").read_text(encoding="utf-8")
    app_js = (REPO_ROOT / "web_ui" / "app.js").read_text(encoding="utf-8")

    # 1. Live language switcher in Settings -> General
    assert 'id="select-ui-language"' in index_html
    assert 'data-i18n="settings.ui_language"' in index_html
    assert "I18N_DICTIONARIES" in utils_js
    assert "applyUiTranslations" in app_js

    # 2. Session Inspector zoom-toolbar wraps cleanly (no right-edge clipping)
    assert ".zoom-toolbar {" in styles_css
    assert ".zoom-btn-group {" in styles_css
    assert "flex-wrap: wrap;" in styles_css
    assert ".zoom-btn-group .btn {" in styles_css

    # 3. Session Compare A/B context menu, 1-click toolbar button & digiKam tooltip parity
    assert "canCompareSess" in app_js
    assert "compareSelectedInSession" in app_js
    assert "session-compare-pair" in app_js
    assert 'inspector.setMode("wipe")' in app_js
    assert 'id="btn-compare-ab-session"' in index_html
    assert 'id="btn-clear-session-selection"' in index_html
    assert "setCompareA(" not in app_js
    assert "Lightroom / darktable / digiKam" in index_html

    # 4. Grouped & 3-language context menu (Session & Library)
    assert 'class="ctx-section-label"' in index_html
    assert 'id="ctx-ai-submenu-wrap"' in index_html
    assert 'id="ctx-file-submenu-wrap"' in index_html
    assert 'data-i18n="ctx.group.ai"' in index_html
    assert 'data-i18n="ctx.group.file"' in index_html
    assert "flip-up" in styles_css
    assert 't("ctx.mark_winner"' in app_js


def test_i18n_translations_and_english_fallback_via_node() -> None:
    node = shutil.which("node")
    if not node:
        return
    utils_uri = (REPO_ROOT / "web_ui" / "utils.js").resolve().as_uri()
    script = f"""
    import {{ t, normalizeUiLanguage, I18N_DICTIONARIES }} from {utils_uri!r};
    if (normalizeUiLanguage('de-CH') !== 'de') process.exit(1);
    if (normalizeUiLanguage('fr-FR') !== 'fr') process.exit(2);
    if (normalizeUiLanguage('xx') !== 'en') process.exit(3);
    if (t('lib.sync', '', 'de') !== 'Synchronisieren') process.exit(4);
    if (t('lib.sync', '', 'fr') !== 'Synchroniser') process.exit(5);
    if (t('missing.key', 'FallbackVal', 'de') !== 'FallbackVal') process.exit(6);
    const enKeys = Object.keys(I18N_DICTIONARIES.en);
    for (const lang of ['de', 'fr']) {{
      for (const k of enKeys) {{
        if (!I18N_DICTIONARIES[lang][k]) {{
          console.error('Missing key', lang, k);
          process.exit(7);
        }}
      }}
    }}
    console.log('I18N_OK', enKeys.length);
    """
    proc = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "I18N_OK" in proc.stdout

    # Verify every data-i18n / data-i18n-placeholder key in index.html exists in EN/DE/FR
    import re
    index_html = (REPO_ROOT / "web_ui" / "index.html").read_text(encoding="utf-8")
    used_keys = sorted(
        set(re.findall(r'data-i18n(?:-placeholder)?="([^"]+)"', index_html))
    )
    assert len(used_keys) >= 50
    check_script = f"""
    import {{ I18N_DICTIONARIES }} from {utils_uri!r};
    const keys = {used_keys!r};
    for (const lang of ['en', 'de', 'fr']) {{
      for (const k of keys) {{
        if (!I18N_DICTIONARIES[lang][k]) {{
          console.error('Missing translation:', lang, k);
          process.exit(9);
        }}
      }}
    }}
    console.log('ALL_HTML_KEYS_OK', keys.length);
    """
    proc2 = subprocess.run(
        [node, "--input-type=module", "-e", check_script],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "ALL_HTML_KEYS_OK" in proc2.stdout
