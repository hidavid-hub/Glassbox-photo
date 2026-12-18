## Summary
- Briefly describe what this PR changes and why.

## Safety & Architecture Checklist
- [ ] **Read-Only Originals & Catalogs:** Never mutates original photo/RAW/video bytes, Lightroom `.lrcat`, or darktable `library.db` directly (edits stay strictly in `.xmp` sidecars, reversible Vault/Hardlink commands, or one-way catalog bridge actions).
- [ ] **Zero-Build / Strict CSP UI:** No inline `<script>` blocks, no inline `on*=` HTML attributes, and no native `window.alert` / `confirm` / `prompt` dialogs.
- [ ] **Verification Passed Locally:**
  - `python tools/audit_contracts.py`
  - `bandit -r backend web_api utils main.py -ll -q`
  - `pytest tests -q`
