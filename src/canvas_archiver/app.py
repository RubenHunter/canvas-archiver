"""The web UI: start it with ``canvas-archiver``."""

from __future__ import annotations

import argparse
import urllib.request
from pathlib import Path

from canvas_archiver import __version__, gdrive
from canvas_archiver.canvas import CanvasClient, CanvasError, archive_courses
from canvas_archiver.localapp import (
    Job,
    LocalApp,
    UserError,
    chosen_folder,
    fix_missing_console,
    open_folder,
)
from canvas_archiver.report import Report


class CanvasApp:
    def __init__(self) -> None:
        self.client: CanvasClient | None = None  # holds the token, in memory only
        self.courses: dict[int, dict] = {}
        self.app = LocalApp(
            "canvas_archiver",
            {
                "start": self.start,
                "connect": self.connect,
                "archive": self.archive,
                "drive-status": self.drive_status,
                "drive-setup": self.drive_setup,
                "drive": self.drive,
                "open": self.open,
            },
        )

    def start(self, body: dict) -> dict:
        return {"version": __version__, "folder": str(Path.home() / "Canvas archive")}

    def connect(self, body: dict) -> dict:
        token = str(body.get("token") or "").strip()
        if not token or not token.isascii() or not token.isprintable():
            raise UserError("Paste your Canvas access token first.")
        try:
            client = CanvasClient(str(body.get("url") or ""), token)
            courses = client.courses()
        except CanvasError as e:
            raise UserError(str(e)) from e
        self.client = client
        self.courses = {c["id"]: c for c in courses}
        return {"courses": courses, "site": client.url}

    def archive(self, body: dict) -> dict:
        client = self.client
        if client is None:
            raise UserError("Connect to Canvas first.")
        output = chosen_folder(body, "folder")
        courses = [self.courses[i] for i in body.get("courses", []) if i in self.courses]
        if not courses:
            raise UserError("Choose at least one course.")

        def work(job: Job) -> None:
            report = self._report(job)
            output.mkdir(parents=True, exist_ok=True)
            archive_courses(client, output, courses, report)

        return self.app.start_job("archive", work)

    def drive_status(self, body: dict) -> dict:
        archive = chosen_folder(body, "folder")
        return {
            "files": len(gdrive.find_links(archive)),
            "configured": gdrive.find_client_config(archive) is not None,
            "old_token": str(archive / "token.pickle")
            if (archive / "token.pickle").exists()
            else None,
        }

    def drive_setup(self, body: dict) -> dict:
        try:
            gdrive.save_client_config(str(body.get("credentials") or ""))
        except gdrive.DriveError as e:
            raise UserError(str(e)) from e
        return {}

    def drive(self, body: dict) -> dict:
        archive = chosen_folder(body, "folder")

        def work(job: Job) -> None:
            report = self._report(job)
            report.current = "Waiting for you to sign in to Google in the browser"
            session = gdrive.sign_in(archive)
            report.check_cancelled()
            gdrive.DriveDownloader(archive, session, report).run(gdrive.find_links(archive))

        return self.app.start_job("drive", work)

    def open(self, body: dict) -> dict:
        open_folder(chosen_folder(body, "folder"))
        return {}

    @staticmethod
    def _report(job: Job) -> Report:
        report = Report(on_message=job.log, is_cancelled=job.is_cancelled)
        job.snapshot = report.snapshot
        return report


def self_test() -> int:
    """Used by CI to prove that a packaged app starts and contains its files."""
    import threading

    import google_auth_oauthlib.flow  # noqa: F401  (must be inside the package)

    app = CanvasApp().app
    threading.Thread(target=app.server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{app.port}/"
    for name in ("", "app.css", "ui.js", "app.js"):
        with urllib.request.urlopen(base + name, timeout=10) as resp:
            if not resp.read():
                return 1
    app.server.shutdown()
    return 0


def main(argv: list[str] | None = None) -> int:
    fix_missing_console()
    parser = argparse.ArgumentParser(
        prog="canvas-archiver", description="Archive your Canvas courses in the browser."
    )
    parser.add_argument("--no-browser", action="store_true", help="only print the address")
    parser.add_argument("--self-test", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    CanvasApp().app.serve(open_browser=not args.no_browser)
    return 0
