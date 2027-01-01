"""GlassBox Photo — Automatic Pre-Upgrade Snapshot Safety Feature (v9.30.8+).

Before any version upgrade touches SQLite schemas (`library.db`, `people.db`)
or settings files, GlassBox Photo automatically writes a compact, atomic ZIP
snapshot to `<APP_DIR>/upgrade_backups/pre_v<new>_from_v<old>_<ts>.zip` and
rotates old snapshots (keeping the latest 5). Zero external dependencies,
never blocks or crashes app startup.
"""

from __future__ import annotations

import json
import logging
import os
import time
import zipfile
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

_SNAPSHOT_FILES: tuple[str, ...] = (
    "library.db",
    "people.db",
    "settings.json",
    "culling_rules.json",
    "hooks.json",
    "filters.json",
    os.path.join("vault", "metadata.json"),
)
_MAX_SNAPSHOTS = 5


def list_upgrade_snapshots(app_dir: str | Path) -> list[dict[str, Any]]:
    """Return available pre-upgrade snapshots sorted newest-first."""
    bdir = Path(app_dir) / "upgrade_backups"
    if not bdir.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for p in bdir.glob("pre_v*.zip"):
        try:
            st = p.stat()
            out.append(
                {
                    "filename": p.name,
                    "path": str(p),
                    "size_bytes": int(st.st_size),
                    "mtime": float(st.st_mtime),
                }
            )
        except OSError:
            continue
    out.sort(key=lambda r: r["mtime"], reverse=True)
    return out


def _prune_old_snapshots(backup_dir: Path, keep: int = _MAX_SNAPSHOTS) -> int:
    snaps = sorted(
        backup_dir.glob("pre_v*.zip"),
        key=lambda p: p.stat().st_mtime if p.is_file() else 0.0,
        reverse=True,
    )
    removed = 0
    for old in snaps[max(1, int(keep)) :]:
        try:
            old.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def create_pre_upgrade_snapshot(
    app_dir: str | Path,
    *,
    from_version: str,
    to_version: str,
    keep: int = _MAX_SNAPSHOTS,
) -> dict[str, Any]:
    """Create a compact atomic ZIP snapshot of core user databases and configs."""
    root = Path(app_dir)
    backup_dir = root / "upgrade_backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    safe_from = "".join(c if (c.isalnum() or c in "._-") else "_" for c in str(from_version or "unknown"))[:24]
    safe_to = "".join(c if (c.isalnum() or c in "._-") else "_" for c in str(to_version or "unknown"))[:24]
    stamp = time.strftime("%Y%m%d_%H%M%S")
    out_zip = backup_dir / f"pre_v{safe_to}_from_v{safe_from}_{stamp}.zip"
    tmp_zip = out_zip.with_suffix(".zip.tmp")

    included: list[str] = []
    try:
        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for rel in _SNAPSHOT_FILES:
                src = root / rel
                if src.is_file():
                    zf.write(src, arcname=rel.replace("\\", "/"))
                    included.append(rel.replace("\\", "/"))
            manifest = {
                "from_version": str(from_version),
                "to_version": str(to_version),
                "created_at": int(time.time()),
                "files": included,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
        os.replace(tmp_zip, out_zip)
        pruned = _prune_old_snapshots(backup_dir, keep=keep)
        return {
            "created": True,
            "path": str(out_zip),
            "filename": out_zip.name,
            "file_count": len(included),
            "size_bytes": int(out_zip.stat().st_size),
            "pruned": pruned,
        }
    except Exception as exc:
        logger.warning("Pre-upgrade snapshot skipped: %s", exc)
        if tmp_zip.is_file():
            try:
                tmp_zip.unlink()
            except OSError:
                pass
        return {"created": False, "error": str(exc)}


def ensure_pre_upgrade_snapshot_if_needed(
    app_dir: str | Path,
    current_version: str,
    *,
    settings_file: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Check settings.json `last_launched_version`; snapshot before upgrading if changed."""
    root = Path(app_dir)
    sfile = Path(settings_file) if settings_file is not None else (root / "settings.json")
    prev_version = ""
    if sfile.is_file():
        try:
            raw = json.loads(sfile.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                prev_version = str(raw.get("last_launched_version") or "").strip()
        except Exception:
            prev_version = ""

    # Only snapshot when there is an existing installation upgrading to a different version
    has_existing_data = any((root / rel).is_file() for rel in ("library.db", "people.db", "settings.json"))
    if not has_existing_data or prev_version == str(current_version).strip():
        return {"created": False, "reason": "up_to_date_or_fresh", "from_version": prev_version}

    res = create_pre_upgrade_snapshot(
        root,
        from_version=prev_version or "legacy",
        to_version=str(current_version).strip(),
    )
    return res
