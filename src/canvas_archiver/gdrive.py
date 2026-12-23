"""Downloads the Google Drive files that a Canvas archive links to."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path

import requests

from canvas_archiver.files import (
    safe_name,
    with_suffix_text,
    write_private_text,
    write_stream,
    write_text,
)
from canvas_archiver.report import Report

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
API = "https://www.googleapis.com/drive/v3/files"
SHARED = "_shared_files"

_OFFICE = "application/vnd.openxmlformats-officedocument."
EXPORTS = {
    "application/vnd.google-apps.document": (_OFFICE + "wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.presentation": (
        _OFFICE + "presentationml.presentation",
        ".pptx",
    ),
    "application/vnd.google-apps.spreadsheet": (_OFFICE + "spreadsheetml.sheet", ".xlsx"),
}

_FILE_ID = re.compile(r"(?:/d/|[?&]id=)([a-zA-Z0-9_-]{25,60})(?![a-zA-Z0-9_-])")


class DriveError(Exception):
    """A Google Drive problem described in plain words."""


def config_dir() -> Path:
    """Private per-user folder, outside the archive so sharing an archive is safe."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "canvas-archiver"


def extract_file_id(url: str) -> str | None:
    match = _FILE_ID.search(url)
    return match.group(1) if match else None


def find_links(archive: Path) -> dict[str, list[tuple[str, str]]]:
    """Map each Drive file id to the (course folder, module) pairs that link to it."""
    found: dict[str, list[tuple[str, str]]] = {}
    for txt in sorted(archive.glob("*/GoogleDrive_Links/*.txt")):
        for line in txt.read_text("utf-8", errors="replace").splitlines():
            file_id = extract_file_id(line)
            if file_id:
                places = found.setdefault(file_id, [])
                place = (txt.parent.parent.name, txt.stem)
                if place not in places:
                    places.append(place)
    return found


def save_client_config(text: str) -> None:
    """Check and store the OAuth client file downloaded from Google Cloud."""
    try:
        valid = "client_id" in json.loads(text)["installed"]
    except (ValueError, KeyError, TypeError):
        valid = False
    if not valid:
        raise DriveError(
            "This is not a Google 'Desktop app' credentials file. "
            "Create an OAuth client of type Desktop app and download its JSON."
        )
    write_private_text(config_dir() / "credentials.json", text)


def find_client_config(archive: Path) -> Path | None:
    for folder in (config_dir(), archive, Path.cwd()):  # the last two are version 1 locations
        if (folder / "credentials.json").is_file():
            return folder / "credentials.json"
    return None


def sign_in(archive: Path) -> requests.Session:
    """Return a session signed in to Google, opening the browser when needed."""
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import AuthorizedSession, Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    token_path = config_dir() / "google-token.json"
    creds = None
    if token_path.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
            if not creds.valid:
                creds.refresh(Request())
        except (ValueError, GoogleAuthError):
            creds = None  # expired or revoked: sign in again
    if creds is None:
        client = find_client_config(archive)
        if client is None:
            raise DriveError("Google Drive is not set up yet: credentials.json is missing.")
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(client), SCOPES)
            creds = flow.run_local_server(port=0, timeout_seconds=300)
        except Exception as e:  # the OAuth libraries raise many unrelated types
            raise DriveError(f"Google sign-in did not finish: {e}") from e
    write_private_text(token_path, creds.to_json())
    return AuthorizedSession(creds)


class DriveDownloader:
    def __init__(
        self, archive: Path, session: requests.Session, report: Report, delay: float = 0.2
    ):
        self.archive = archive
        self.session = session
        self.report = report
        self.delay = delay
        self.shared = archive / SHARED
        self.manifest_path = self.shared / "manifest.json"
        try:
            manifest = json.loads(self.manifest_path.read_text("utf-8"))
            self.manifest = manifest if isinstance(manifest, dict) else {}
        except (OSError, ValueError):
            self.manifest = {}

    def run(self, links: dict[str, list[tuple[str, str]]], force: bool = False) -> None:
        self.report.total = len(links)
        try:
            for file_id, places in sorted(links.items()):
                self.report.check_cancelled()
                self.report.current = " / ".join(places[0])
                try:
                    source = self._existing(file_id) if not force else None
                    if source:
                        self.report.skipped += 1
                    else:
                        source = self._fetch(file_id)
                        self.report.downloaded += 1
                        self.report.message(source.name, "ok")
                        time.sleep(self.delay)
                    for course, module in places:
                        self._place(source, file_id, course, module)
                except (DriveError, OSError, requests.RequestException) as e:
                    self.report.problem(" / ".join(places[0]), file_id, str(e))
                self.report.done += 1
        finally:
            write_text(self.manifest_path, json.dumps(self.manifest, indent=2, ensure_ascii=False))

    def _existing(self, file_id: str) -> Path | None:
        name = (self.manifest.get(file_id) or {}).get("filename")
        path = self.shared / file_id / safe_name(name) if name else None
        return path if path and path.is_file() else None

    def _get(self, url: str, params: dict, stream: bool = False) -> requests.Response:
        error = "could not connect to Google"
        for attempt in range(4):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            try:
                resp = self.session.get(url, params=params, stream=stream, timeout=(10, 120))
            except (requests.ConnectionError, requests.Timeout):
                continue
            if resp.ok:
                return resp
            text = resp.text
            if resp.status_code == 429 or resp.status_code >= 500 or "ateLimitExceeded" in text:
                error = "Google Drive is busy, try again later"
                continue
            if "exportSizeLimitExceeded" in text:
                raise DriveError("too large for Google to convert, download it by hand")
            if "accessNotConfigured" in text:
                raise DriveError("the Google Drive API is not enabled in your Google project")
            if resp.status_code == 403:
                raise DriveError("no access: the owner did not allow downloads for your account")
            if resp.status_code == 404:
                raise DriveError("not found, or not shared with your Google account")
            raise DriveError(f"Google returned error {resp.status_code}")
        raise DriveError(error)

    def _fetch(self, file_id: str) -> Path:
        url = f"{API}/{file_id}"
        meta = self._get(
            url, {"fields": "id,name,mimeType,size", "supportsAllDrives": "true"}
        ).json()
        mime = meta.get("mimeType", "")
        name = safe_name(meta.get("name"))
        size = None
        if mime in EXPORTS:
            export_mime, ext = EXPORTS[mime]
            name = name if name.lower().endswith(ext) else name + ext
            resp = self._get(f"{url}/export", {"mimeType": export_mime}, stream=True)
        elif mime.startswith("application/vnd.google-apps."):
            raise DriveError(f"Google {mime.rsplit('.', 1)[1]} links cannot be downloaded")
        else:
            size = int(meta["size"]) if "size" in meta else None
            resp = self._get(url, {"alt": "media", "supportsAllDrives": "true"}, stream=True)

        def chunks() -> Iterator[bytes]:
            for chunk in resp.iter_content(64 * 1024):
                self.report.check_cancelled()
                yield chunk

        target = self.shared / file_id / name
        with resp:
            write_stream(target, chunks(), size)
        self.manifest[file_id] = {
            "filename": name,
            "mimeType": mime,
            "downloaded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        return target

    def _place(self, source: Path, file_id: str, course: str, module: str) -> None:
        """Make the shared file show up in the module folder (a link, or a copy on Windows)."""
        folder = self.archive / course / "GoogleDrive_Files" / module
        folder.mkdir(parents=True, exist_ok=True)
        unique = with_suffix_text(source.name, f"[{file_id[:8]}]")
        for target in (folder / source.name, folder / unique):
            if target.is_symlink():
                if target.resolve() == source.resolve():
                    return
                if not target.exists():
                    target.unlink()  # dangling link left by an older run
            elif target.exists() and target.stat().st_size == source.stat().st_size:
                return
            if not target.exists():
                try:
                    target.symlink_to(os.path.relpath(source, folder))
                except OSError:
                    shutil.copy2(source, target)
                return
