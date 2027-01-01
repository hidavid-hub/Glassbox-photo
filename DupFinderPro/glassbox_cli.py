"""GlassBox Photo — Headless Automation CLI (v9.30.0+).

100% headless command-line interface for NAS (Synology / Unraid), Linux cron /
systemd timers, and local scripting — zero GUI / PyWebView imports required.

Subcommands:
    status         Show version, library root count, photo count, and DB info
    sync           Run non-destructive Library Sync across registered folders
    scrub          Run xxHash64 Bit-Rot verification (exit 2 if issues found)
    backup-audit   Audit 3-2-1 backup redundancy across drives (exit 2 if gaps)
    xmp-conflicts  Check GlassBox DB vs. on-disk .xmp sidecars (exit 2 if conflicts)
    gpx-tag        Match a .gpx track to photos and optionally write .xmp GPS
    export         Run Privacy-Safe batch export (JPEG/WebP/AVIF, No-GPS, presets)
    trips          List detected Trip Chapters or export an Offline Travel Story HTML
    hooks          Inspect or test local automation hooks

Exit codes:
    0  Success (clean)
    1  Usage or runtime error
    2  Audit findings detected (bit-rot, missing backup redundancy, XMP conflicts)
"""

from __future__ import annotations

from contextlib import closing
import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

# Ensure DupFinderPro root is on sys.path when invoked from anywhere
_APP_ROOT = Path(__file__).resolve().parent
if str(_APP_ROOT) not in sys.path:
    sys.path.insert(0, str(_APP_ROOT))

from config import APP_NAME, APP_VERSION  # noqa: E402


def _emit(payload: dict[str, Any], *, as_json: bool, lines: Sequence[str] = ()) -> None:
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        return
    if lines:
        for line in lines:
            print(line)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _open_store(db_path: Optional[str] = None) -> Any:
    from backend.library_store import LibraryStore

    if db_path:
        return LibraryStore(db_path=str(Path(db_path).resolve()))
    return LibraryStore()


def _close_store(store: Any) -> None:
    close_fn = getattr(store, "close", None)
    if callable(close_fn):
        close_fn()


def _cmd_status(args: argparse.Namespace) -> int:
    store = _open_store(args.db)
    try:
        roots = store.list_roots()
        offline_roots = sum(1 for r in roots if not os.path.isdir(str(r.get("path") or "")))
        with closing(store._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) FROM media_items").fetchone()
            total_photos = int(row[0] or 0) if row else 0
        db_file = Path(str(getattr(store, "db_path", "")))
        db_size = db_file.stat().st_size if db_file.is_file() else 0
        payload = {
            "ok": True,
            "app": APP_NAME,
            "version": APP_VERSION,
            "db_path": str(db_file),
            "db_size_bytes": db_size,
            "roots_count": len(roots),
            "offline_roots": offline_roots,
            "total_photos": total_photos,
        }
        _emit(
            payload,
            as_json=args.json,
            lines=[
                f"{APP_NAME} CLI v{APP_VERSION}",
                f"Database: {db_file} ({db_size / (1024 * 1024):.2f} MB)",
                f"Roots:    {len(roots)} ({offline_roots} offline)",
                f"Photos:   {total_photos}",
            ],
        )
        return 0
    finally:
        _close_store(store)


def _cmd_sync(args: argparse.Namespace) -> int:
    from backend.library_sync import LibrarySyncWorker

    store = _open_store(args.db)
    try:
        if args.root:
            root_path = str(Path(args.root).resolve())
            if not os.path.isdir(root_path):
                _emit({"ok": False, "error": f"Root directory not found: {root_path}"}, as_json=args.json)
                return 1
            store.add_root(root_path)

        engine = LibrarySyncWorker(store)
        summary = engine.sync(force_reindex=bool(args.refresh_xmp), compute_clip=False)
        payload = {"ok": True, "summary": summary}
        _emit(
            payload,
            as_json=args.json,
            lines=[
                f"Sync complete: added={summary.get('added', 0)} updated={summary.get('updated', 0)} "
                f"skipped={summary.get('skipped', 0)} removed={summary.get('removed', 0)} "
                f"({summary.get('duration_sec', 0):.2f}s)",
            ],
        )
        return 0
    finally:
        _close_store(store)


def _cmd_scrub(args: argparse.Namespace) -> int:
    from backend.integrity_scrub import IntegrityScrubWorker

    store = _open_store(args.db)
    try:
        scrubber = IntegrityScrubWorker(store)
        report = scrubber.scrub(
            max_files=max(1, int(args.limit or 500)),
            only_unscrubbed=bool(getattr(args, "only_unscrubbed", False)),
        )
        corrupted = int(report.get("suspected_bitrot") or 0) + int(report.get("zero_byte") or 0)
        missing = int(report.get("unreadable") or 0)
        exit_code = 2 if (corrupted > 0 or missing > 0) else 0
        payload = {"ok": exit_code == 0, "report": report}
        _emit(
            payload,
            as_json=args.json,
            lines=[
                f"Scrub finished: ok={report.get('ok', 0)} processed={report.get('processed', 0)} "
                f"corrupted={corrupted} unreadable={missing}",
            ],
        )
        return exit_code
    finally:
        _close_store(store)


def _cmd_backup_audit(args: argparse.Namespace) -> int:
    from backend.backup_auditor import audit_backup_redundancy

    store = _open_store(args.db)
    try:
        report = audit_backup_redundancy(
            store,
            scope=str(getattr(args, "scope", "important") or "important"),
            min_rating=max(1, min(5, int(getattr(args, "min_rating", 4) or 4))),
            include_offline=True,
            limit=max(1, min(1000, int(getattr(args, "limit", 100) or 100))),
        )
        summary = report.get("summary") or {}
        unprotected = int(summary.get("spof_count") or report.get("total_spof") or 0)
        protected = int(summary.get("redundant_count") or 0)
        total = int(summary.get("total_checked") or 0)
        exit_code = 2 if unprotected > 0 else 0
        payload = {"ok": exit_code == 0, "report": report}
        _emit(
            payload,
            as_json=args.json,
            lines=[
                f"Backup audit ({report.get('scope', 'important')}): total={total} "
                f"redundant={protected} spof={unprotected}",
            ],
        )
        return exit_code
    finally:
        _close_store(store)


def _cmd_xmp_conflicts(args: argparse.Namespace) -> int:
    from backend.xmp_writer import detect_xmp_conflict

    store = _open_store(args.db)
    try:
        limit = max(1, min(5000, int(args.limit or 500)))
        page = store.query_items(limit=limit, offset=0)
        items = page.get("items") or []
        conflicts: list[dict[str, Any]] = []
        for item in items:
            p_str = str(item.get("path") or item.get("canonical_path") or "").strip()
            if not p_str:
                continue
            raw_r = item.get("xmp_rating")
            db_rating = 0 if raw_r is None else int(raw_r)
            db_label = str(item.get("xmp_label") or "")
            db_tags = list(item.get("xmp_tags") or [])
            try:
                res = detect_xmp_conflict(
                    p_str,
                    db_rating=db_rating,
                    db_label=db_label,
                    db_tags=db_tags,
                )
            except ValueError:
                continue
            if res.get("has_conflict"):
                conflicts.append(res)

        exit_code = 2 if len(conflicts) > 0 else 0
        payload = {
            "ok": exit_code == 0,
            "checked": len(items),
            "conflict_count": len(conflicts),
            "conflicts": conflicts,
        }
        _emit(
            payload,
            as_json=args.json,
            lines=[f"XMP conflict scan: {len(conflicts)} conflict(s) found across {len(items)} photo(s)."],
        )
        return exit_code
    finally:
        _close_store(store)


def _cmd_gpx_tag(args: argparse.Namespace) -> int:
    from backend.gpx_matcher import MAX_GPX_BYTES, match_photos_to_gpx, parse_gpx_xml
    from backend.xmp_writer import write_xmp_gps
    from config import SUPPORTED_IMAGE_EXTENSIONS

    gpx_path = Path(args.gpx).resolve()
    folder_path = Path(args.folder).resolve()
    if not gpx_path.is_file():
        _emit({"ok": False, "error": f"GPX file not found: {gpx_path}"}, as_json=args.json)
        return 1
    if not folder_path.is_dir():
        _emit({"ok": False, "error": f"Photo folder not found: {folder_path}"}, as_json=args.json)
        return 1
    if gpx_path.stat().st_size > MAX_GPX_BYTES:
        _emit(
            {"ok": False, "error": f"GPX file exceeds {MAX_GPX_BYTES // (1024 * 1024)} MB limit"},
            as_json=args.json,
        )
        return 1

    photo_paths: list[str] = []
    for root_dir, _, files in os.walk(folder_path):
        for fn in files:
            if os.path.splitext(fn)[1].lower() in SUPPORTED_IMAGE_EXTENSIONS:
                photo_paths.append(os.path.join(root_dir, fn))

    gpx_xml = gpx_path.read_text(encoding="utf-8", errors="replace")
    track = parse_gpx_xml(gpx_xml)
    matches = match_photos_to_gpx(
        photo_paths,
        track["trackpoints"],
        timezone_offset_min=int(round(float(args.tz_offset or 0.0) * 60.0)),
        clock_drift_sec=int(round(float(args.drift_sec or 0.0))),
        max_gap_sec=int(round(max(0.0, float(args.max_gap_min or 60.0)) * 60.0)),
    )
    matched_items = [m for m in matches if m.get("status") == "matched"]
    preserved_items = [m for m in matches if m.get("status") == "preserved_exif"]
    unmatched_items = [m for m in matches if m.get("status") == "unmatched"]

    applied = 0
    if args.apply:
        for item in matched_items:
            if item.get("lat") is None or item.get("lon") is None:
                continue
            write_xmp_gps(
                item["path"],
                float(item["lat"]),
                float(item["lon"]),
                gps_alt=item.get("ele"),
            )
            applied += 1

    payload = {
        "ok": True,
        "dry_run": not bool(args.apply),
        "track_name": track.get("track_name", ""),
        "track_points": int(track.get("trackpoint_count") or len(track["trackpoints"])),
        "scanned_photos": len(photo_paths),
        "matched_count": len(matched_items),
        "preserved_exif_count": len(preserved_items),
        "unmatched_count": len(unmatched_items),
        "applied_count": applied,
    }
    _emit(
        payload,
        as_json=args.json,
        lines=[
            f"GPX Tag ({'APPLY' if args.apply else 'DRY-RUN'}): "
            f"matched={payload['matched_count']}/{payload['scanned_photos']} applied={applied}",
        ],
    )
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    from backend.export_pipeline import (
        PrivacyExportOptions,
        export_privacy_safe_batch,
        resolve_export_preset,
    )

    out_dir = str(Path(args.output).resolve())
    paths = [str(Path(p).resolve()) for p in (args.paths or []) if str(p).strip()]
    if not paths:
        _emit({"ok": False, "error": "Provide at least one photo path to export."}, as_json=args.json)
        return 1

    preset = resolve_export_preset(args.preset or "web_2048_no_gps") or {}
    opts = PrivacyExportOptions(
        output_dir=out_dir,
        fmt=str(preset.get("fmt") or "jpeg"),
        quality=int(preset.get("quality") or 88),
        max_edge=int(preset.get("max_edge") or 2048),
        strip_all_exif=bool(preset.get("strip_all_exif", True)),
        strip_gps=bool(preset.get("strip_gps", True)),
        strip_serials=bool(preset.get("strip_serials", True)),
        dry_run=bool(args.dry_run),
        watermark_enabled=bool(args.watermark_text or preset.get("watermark_enabled", False)),
        watermark_text=str(args.watermark_text or ""),
    )
    res = export_privacy_safe_batch(paths, opts)
    payload = {"ok": True, **res}
    _emit(
        payload,
        as_json=args.json,
        lines=[
            f"Export complete ({'DRY-RUN' if args.dry_run else opts.fmt.upper()}): "
            f"exported={res.get('exported_count', 0)} errors={res.get('error_count', 0)} -> {out_dir}",
        ],
    )
    return 0 if int(res.get("error_count") or 0) == 0 else 2


def _cmd_trips(args: argparse.Namespace) -> int:
    from backend.trip_chapters import detect_library_trips, export_trip_story_html

    store = _open_store(args.db)
    try:
        res = detect_library_trips(
            store,
            min_photos_per_trip=max(1, int(args.min_photos or 2)),
            max_trips=max(1, int(args.max_trips or 40)),
        )
        trips = res.get("trips") or []
        if args.export_story:
            target = next((t for t in trips if t.get("trip_id") == args.export_story), None)
            if target is None:
                _emit({"ok": False, "error": f"Trip not found: {args.export_story}"}, as_json=args.json)
                return 1
            out_file = Path(args.output or f"GlassBox_Travel_Story_{args.export_story}.html").resolve()
            exp = export_trip_story_html(target, out_file)
            payload = {"ok": True, **exp}
            _emit(
                payload,
                as_json=args.json,
                lines=[f"Travel Story exported: {exp['path']} ({exp['photo_count']} highlights)"],
            )
            return 0

        payload = {"ok": True, "trip_count": len(trips), "trips": trips}
        lines = [f"Detected {len(trips)} trip(s):"] + [
            f"  - {t['trip_id']}: {t['title']} ({t['day_count']}d, {t['photo_count']} photos, {t['distance_km']} km)"
            for t in trips[:20]
        ]
        _emit(payload, as_json=args.json, lines=lines)
        return 0
    finally:
        _close_store(store)


def _cmd_nightly(args: argparse.Namespace) -> int:
    """Run full NAS/Linux nightly maintenance: Sync -> Integrity Scrub -> 3-2-1 Backup Audit + Local Hooks."""
    from backend.backup_auditor import audit_backup_redundancy
    from backend.integrity_scrub import IntegrityScrubWorker
    from backend.library_sync import LibrarySyncWorker
    from backend.local_hooks import get_hook_manager

    store = _open_store(args.db)
    try:
        if args.root:
            root_path = str(Path(args.root).resolve())
            if not os.path.isdir(root_path):
                _emit({"ok": False, "error": f"Root directory not found: {root_path}"}, as_json=args.json)
                return 1
            store.add_root(root_path)

        sync_summary = LibrarySyncWorker(store).sync(force_reindex=False, compute_clip=False)
        scrub_report = IntegrityScrubWorker(store).scrub(
            max_files=max(1, int(args.scrub_limit or 500)),
            only_unscrubbed=bool(args.only_unscrubbed),
        )
        backup_report = audit_backup_redundancy(
            store,
            scope=str(args.backup_scope or "important"),
            min_rating=int(args.min_rating or 4),
            include_offline=True,
            limit=max(1, int(args.backup_limit or 100)),
        )

        corrupted = int(scrub_report.get("suspected_bitrot") or 0)
        zero_byte = int(scrub_report.get("zero_byte") or 0)
        unreadable = int(scrub_report.get("unreadable") or 0)
        spof_count = int((backup_report.get("summary") or {}).get("spof_count") or 0)
        has_findings = (corrupted + zero_byte + unreadable + spof_count) > 0

        hook_results: list[dict[str, Any]] = []
        if not args.no_hooks:
            cfg = Path(args.hooks_config).resolve() if getattr(args, "hooks_config", None) else None
            mgr = get_hook_manager(config_path=cfg)
            hook_results.extend(mgr.dispatch_sync("library.sync.completed", {"source": "cli_nightly", **sync_summary}))
            hook_results.extend(
                mgr.dispatch_sync(
                    "scrub.completed",
                    {
                        "source": "cli_nightly",
                        "corrupted": corrupted,
                        "zero_byte": zero_byte,
                        "unreadable": unreadable,
                        "spof_count": spof_count,
                    },
                )
            )

        exit_code = 2 if has_findings else 0
        payload = {
            "ok": exit_code == 0,
            "has_findings": has_findings,
            "sync": sync_summary,
            "scrub": scrub_report,
            "backup_audit": backup_report.get("summary") or {},
            "hooks_dispatched": len(hook_results),
            "hook_results": hook_results,
        }
        _emit(
            payload,
            as_json=args.json,
            lines=[
                f"Nightly complete: sync(added={sync_summary.get('added', 0)}) | "
                f"scrub(bitrot={corrupted}, zero={zero_byte}, unreadable={unreadable}) | "
                f"backup(spof={spof_count}) | hooks={len(hook_results)}",
            ],
        )
        return exit_code
    finally:
        _close_store(store)


def _cmd_hooks(args: argparse.Namespace) -> int:
    from backend.local_hooks import get_hook_manager

    mgr = get_hook_manager()
    if args.hooks_action == "list":
        hooks = mgr.list_hooks()
        _emit(
            {"ok": True, "count": len(hooks), "hooks": hooks},
            as_json=args.json,
            lines=[f"Configured local hooks: {len(hooks)}"] + [
                f"  - {h['id']} [{h['event']}] ({h['kind']}) enabled={h['enabled']}" for h in hooks
            ],
        )
        return 0
    if args.hooks_action == "test":
        event = str(args.event or "library.sync.completed")
        report = mgr.dispatch_sync(event, {"source": "glassbox_cli", "test": True})
        _emit({"ok": True, "event": event, "results": report}, as_json=args.json)
        return 0
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="glassbox-cli",
        description=f"{APP_NAME} v{APP_VERSION} — 100% Local Headless CLI for NAS, Linux & Automation",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} CLI v{APP_VERSION}")
    parser.add_argument("--db", default=None, help="Optional path to library.sqlite database")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")

    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="Show library summary and database statistics")
    p_status.set_defaults(func=_cmd_status)

    p_sync = sub.add_parser("sync", help="Run headless Library Sync")
    p_sync.add_argument("--root", default=None, help="Optional folder to register and sync")
    p_sync.add_argument("--refresh-xmp", action="store_true", help="Force re-reading .xmp sidecars")
    p_sync.set_defaults(func=_cmd_sync)

    p_scrub = sub.add_parser("scrub", help="Run xxHash64 bit-rot integrity scrub")
    p_scrub.add_argument("--limit", type=int, default=500, help="Max files to verify per run")
    p_scrub.add_argument("--only-unscrubbed", action="store_true", help="Only scrub files without a recent baseline")
    p_scrub.set_defaults(func=_cmd_scrub)

    p_backup = sub.add_parser("backup-audit", help="Run 3-2-1 backup redundancy audit")
    p_backup.add_argument(
        "--scope",
        choices=["important", "winners", "rated", "all"],
        default="important",
        help="Audit scope (default: important)",
    )
    p_backup.add_argument("--min-rating", type=int, default=4, help="Minimum star rating for rated/important scope")
    p_backup.add_argument("--limit", type=int, default=100, help="Max SPOF items to include in report")
    p_backup.set_defaults(func=_cmd_backup_audit)

    p_xmp = sub.add_parser("xmp-conflicts", help="Check Library DB vs. on-disk .xmp sidecar conflicts")
    p_xmp.add_argument("--limit", type=int, default=500, help="Max photos to inspect")
    p_xmp.set_defaults(func=_cmd_xmp_conflicts)

    p_gpx = sub.add_parser("gpx-tag", help="Match a GPX track log to photos (non-destructive .xmp)")
    p_gpx.add_argument("--gpx", required=True, help="Path to .gpx file")
    p_gpx.add_argument("--folder", required=True, help="Folder of photos to match")
    p_gpx.add_argument("--tz-offset", type=float, default=0.0, help="Camera timezone offset in hours")
    p_gpx.add_argument("--drift-sec", type=float, default=0.0, help="Camera clock drift in seconds")
    p_gpx.add_argument("--max-gap-min", type=float, default=60.0, help="Maximum interpolation gap in minutes")
    p_gpx.add_argument("--apply", action="store_true", help="Write .xmp GPS sidecars (default: dry-run preview)")
    p_gpx.set_defaults(func=_cmd_gpx_tag)

    p_exp = sub.add_parser("export", help="Run Privacy-Safe batch export (JPEG/WebP/AVIF, No-GPS)")
    p_exp.add_argument("--output", required=True, help="Destination export folder")
    p_exp.add_argument("--preset", default="web_2048_no_gps", help="Export preset ID")
    p_exp.add_argument("--watermark-text", default="", help="Optional subtle watermark text (off when empty)")
    p_exp.add_argument("--dry-run", action="store_true", help="Preview without writing files")
    p_exp.add_argument("paths", nargs="+", help="Source photo paths")
    p_exp.set_defaults(func=_cmd_export)

    p_trips = sub.add_parser("trips", help="List detected Trip Chapters or export Offline Travel Story HTML")
    p_trips.add_argument("--min-photos", type=int, default=2, help="Minimum photos per trip")
    p_trips.add_argument("--max-trips", type=int, default=40, help="Maximum trips to return")
    p_trips.add_argument("--export-story", default=None, help="Trip ID to export as standalone HTML")
    p_trips.add_argument("--output", default=None, help="Output .html path for --export-story")
    p_trips.set_defaults(func=_cmd_trips)

    p_nightly = sub.add_parser(
        "nightly",
        help="Run Sync -> Integrity Scrub -> 3-2-1 Backup Audit + Local Hook notifications",
    )
    p_nightly.add_argument("--root", default=None, help="Optional folder to register before syncing")
    p_nightly.add_argument("--scrub-limit", type=int, default=500, help="Max files to verify in scrub")
    p_nightly.add_argument("--only-unscrubbed", action="store_true", help="Only scrub unscrubbed files")
    p_nightly.add_argument(
        "--backup-scope",
        choices=["important", "winners", "rated", "all"],
        default="important",
        help="3-2-1 backup audit scope",
    )
    p_nightly.add_argument("--min-rating", type=int, default=4, help="Min star rating for backup audit")
    p_nightly.add_argument("--backup-limit", type=int, default=100, help="Max SPOF items in report")
    p_nightly.add_argument("--no-hooks", action="store_true", help="Disable local hook dispatch")
    p_nightly.add_argument("--hooks-config", default=None, help="Optional custom hooks.json path")
    p_nightly.set_defaults(func=_cmd_nightly)

    p_hooks = sub.add_parser("hooks", help="Inspect or test local automation hooks")
    p_hooks.add_argument("hooks_action", choices=["list", "test"], help="Action")
    p_hooks.add_argument("--event", default="library.sync.completed", help="Event name for 'test'")
    p_hooks.set_defaults(func=_cmd_hooks)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except SystemExit:
        raise
    except Exception as exc:
        _emit({"ok": False, "error": str(exc)}, as_json=bool(getattr(args, "json", False)))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
