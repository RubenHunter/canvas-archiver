"""Command line versions of both steps: ``canvas-archive`` and ``canvas-gdrive``."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from canvas_archiver import __version__, gdrive
from canvas_archiver.canvas import CanvasClient, CanvasError, archive_courses
from canvas_archiver.localapp import fix_missing_console
from canvas_archiver.report import Report

SIGNS = {"info": " ", "ok": "+", "warn": "!", "error": "x"}


def _report() -> Report:
    return Report(on_message=lambda level, text: print(SIGNS[level], text, flush=True))


def _finish(report: Report) -> int:
    print(
        f"\nDone. {report.downloaded} downloaded, {report.skipped} already up to date, "
        f"{len(report.problems)} problems."
    )
    for p in report.problems:
        print(f"  {p.where}: {p.name}: {p.reason}")
    return 1 if report.problems else 0


def archive_main(argv: list[str] | None = None) -> int:
    fix_missing_console()
    parser = argparse.ArgumentParser(
        prog="canvas-archive", description="Download your Canvas courses."
    )
    parser.add_argument(
        "--api-key",
        help="Canvas token. Safer: set CANVAS_API_KEY, or leave it out and type it when asked",
    )
    parser.add_argument("--canvas-url", default="https://canvas.kdg.be")
    parser.add_argument("--output", type=Path, default=Path("archive"))
    parser.add_argument(
        "--course", type=int, action="append", metavar="ID", help="only this course (repeatable)"
    )
    parser.add_argument("--list", action="store_true", help="list your courses and stop")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    token = args.api_key or os.environ.get("CANVAS_API_KEY")
    if not token and sys.stdin.isatty():
        token = getpass.getpass("Canvas access token: ")
    if not token:
        parser.error("no token: set CANVAS_API_KEY or use --api-key")

    try:
        client = CanvasClient(args.canvas_url, token)
        courses = client.courses()
    except CanvasError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    if args.list:
        for c in courses:
            print(f"{c['id']:>8}  {c['name']}  {c['term']}")
        return 0
    if args.course:
        missing = set(args.course) - {c["id"] for c in courses}
        if missing:
            print(f"Error: no access to course {sorted(missing)}", file=sys.stderr)
            return 2
        courses = [c for c in courses if c["id"] in args.course]

    report = _report()
    try:
        archive_courses(client, args.output, courses, report)
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
        return 130
    return _finish(report)


def gdrive_main(argv: list[str] | None = None) -> int:
    fix_missing_console()
    parser = argparse.ArgumentParser(
        prog="canvas-gdrive", description="Download Google Drive files linked in an archive."
    )
    parser.add_argument("--dir", type=Path, default=Path("archive"), help="archive folder")
    parser.add_argument("--dry-run", action="store_true", help="only count the links")
    parser.add_argument("--force", action="store_true", help="download everything again")
    parser.add_argument("--delay", type=float, default=0.2, help="seconds between files")
    args = parser.parse_args(argv)

    links = gdrive.find_links(args.dir)
    print(f"{len(links)} Google Drive files linked in {args.dir}")
    if args.dry_run or not links:
        return 0
    if (args.dir / "token.pickle").exists():
        print(
            f"! {args.dir / 'token.pickle'} is a Google login from version 1. "
            "It is no longer used: delete it before you share this folder."
        )
    report = _report()
    try:
        session = gdrive.sign_in(args.dir)
        gdrive.DriveDownloader(args.dir, session, report, args.delay).run(links, args.force)
    except gdrive.DriveError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue.")
        return 130
    return _finish(report)
