from __future__ import annotations

import argparse
from pathlib import Path

from .core import SYSTEMS, apply_safe_renames, move_older_versions, move_remove_candidates, scan, write_reports


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rom_cleanup")
    subparsers = parser.add_subparsers(dest="command", required=True)

    scan_parser = subparsers.add_parser("scan", help="Scan a ROM library and generate cleanup reports")
    scan_parser.add_argument("--root", type=Path, required=True, help="Scan root, for example ~/Desktop/roms")
    scan_parser.add_argument(
        "--systems",
        nargs="+",
        choices=sorted(SYSTEMS.keys()),
        default=sorted(SYSTEMS.keys()),
        help="Systems to scan",
    )
    scan_parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output directory for reports. Defaults to <root>/reports",
    )
    scan_parser.set_defaults(func=run_scan)

    apply_renames = subparsers.add_parser("apply-renames", help="Placeholder for future rename application")
    apply_renames.set_defaults(func=run_placeholder)

    move_japan_only = subparsers.add_parser("move-japan-only", help="Placeholder for future Japan-only moves")
    move_japan_only.set_defaults(func=run_placeholder)

    move_remove_candidates = subparsers.add_parser(
        "move-remove-candidates", help="Move quarantine candidates based on the current quarantine plan"
    )
    move_group = move_remove_candidates.add_mutually_exclusive_group()
    move_group.add_argument("--dry-run", action="store_true", help="Preview moves without changing files")
    move_group.add_argument("--apply", action="store_true", help="Perform the moves")
    move_remove_candidates.set_defaults(func=run_move_remove_candidates, dry_run=True, apply=False)

    move_older_versions = subparsers.add_parser(
        "move-older-versions", help="Move older-version candidates based on the current older_versions report"
    )
    move_group = move_older_versions.add_mutually_exclusive_group()
    move_group.add_argument("--dry-run", action="store_true", help="Preview moves without changing files")
    move_group.add_argument("--apply", action="store_true", help="Perform the moves")
    move_older_versions.set_defaults(func=run_move_older_versions, dry_run=True, apply=False)

    apply_safe_renames = subparsers.add_parser(
        "apply-safe-renames", help="Rename files listed in the current safe_rename report"
    )
    move_group = apply_safe_renames.add_mutually_exclusive_group()
    move_group.add_argument("--dry-run", action="store_true", help="Preview renames without changing files")
    move_group.add_argument("--apply", action="store_true", help="Perform the renames")
    apply_safe_renames.set_defaults(func=run_apply_safe_renames, dry_run=True, apply=False)
    return parser


def run_scan(args: argparse.Namespace) -> int:
    root = args.root.expanduser().resolve()
    output = (args.output.expanduser().resolve() if args.output else root / "reports")
    report = scan(root, args.systems)
    write_reports(report, output)
    print(f"Wrote reports to {output}")
    print(f"Scanned {report.files_scanned} files across {len(report.systems)} systems")
    return 0


def run_placeholder(_: argparse.Namespace) -> int:
    print("Not implemented yet. Reports only.")
    return 0


def run_move_remove_candidates(args: argparse.Namespace) -> int:
    project_root = Path.cwd().resolve()
    apply_changes = bool(args.apply)
    result = move_remove_candidates(project_root, apply_changes=apply_changes)
    mode = "apply" if apply_changes else "dry-run"
    print(f"Processed {result['summary']['planned']} quarantine candidates in {mode} mode")
    print(f"Wrote quarantine move log to {project_root / 'reports' / 'quarantine_move_log.md'}")
    return 0


def run_move_older_versions(args: argparse.Namespace) -> int:
    project_root = Path.cwd().resolve()
    apply_changes = bool(args.apply)
    result = move_older_versions(project_root, apply_changes=apply_changes)
    mode = "apply" if apply_changes else "dry-run"
    print(f"Processed {result['summary']['planned']} older-version candidates in {mode} mode")
    print(f"Wrote older-version move log to {project_root / 'reports' / 'older_versions_move_log.md'}")
    return 0


def run_apply_safe_renames(args: argparse.Namespace) -> int:
    project_root = Path.cwd().resolve()
    apply_changes = bool(args.apply)
    result = apply_safe_renames(project_root, apply_changes=apply_changes)
    mode = "apply" if apply_changes else "dry-run"
    print(f"Processed {result['summary']['planned']} safe renames in {mode} mode")
    print(f"Wrote safe-rename log to {project_root / 'reports' / 'safe_rename_log.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)
