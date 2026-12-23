"""Canvas API client and course archiver."""

from __future__ import annotations

import html
import json
import re
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import unquote_plus, urljoin, urlparse

import requests

from canvas_archiver import __version__
from canvas_archiver.files import (
    keep_older_copy,
    safe_name,
    with_suffix_text,
    write_stream,
    write_text,
)
from canvas_archiver.report import Report

LINK_DOMAINS = (
    "docs.google.com",
    "drive.google.com",
    "sheets.google.com",
    "slides.google.com",
    "youtube.com",
    "youtu.be",
    "vimeo.com",
)
STATE_FILE = ".canvas-archiver.json"

_URL = re.compile(r"https?://[^\s<>\"{}|\\^`\[\]]+")
_CANVAS_FILE = re.compile(r"(?:src|href|data-api-endpoint)=\"([^\"]*/files/(\d+)[^\"]*)\"")


class CanvasError(Exception):
    """A Canvas problem described in words a student can act on."""


def normalize_url(url: str) -> str:
    """Accept ``canvas.school.edu`` or any page URL and return the site root."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    parts = urlparse(url)
    if not parts.hostname:
        raise CanvasError("That does not look like a web address.")
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise CanvasError("The Canvas address must start with https:// to keep your token safe.")
    return f"{parts.scheme}://{parts.netloc}"


def is_external_link(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in LINK_DOMAINS)


def extract_links(body: str | None) -> set[str]:
    """External file and video links in a piece of Canvas HTML."""
    urls = (html.unescape(u).rstrip("),;.:!?'") for u in _URL.findall(body or ""))
    return {u for u in urls if is_external_link(u)}


class CanvasClient:
    def __init__(self, url: str, token: str, session: requests.Session | None = None):
        self.url = normalize_url(url)
        self._auth = {"Authorization": f"Bearer {token.strip()}"}
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = f"canvas-archiver/{__version__}"

    def get(self, url: str, *, params=None, stream=False, retries: int = 4) -> requests.Response:
        """GET with retries. The token is only ever sent to the Canvas site itself."""
        headers = self._auth if url.startswith(self.url + "/") else {}
        error = "no response"
        for attempt in range(retries):
            if attempt:
                time.sleep(2 ** (attempt - 1))
            try:
                resp = self.session.get(
                    url, params=params, headers=headers, stream=stream, timeout=(10, 60)
                )
            except (requests.ConnectionError, requests.Timeout):
                error = "could not connect"
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                error = f"Canvas is busy (error {resp.status_code})"
                resp.close()
                continue
            if resp.status_code == 403 and "rate limit" in resp.text[:200].lower():
                error = "Canvas asked us to slow down"
                continue
            if resp.status_code == 401 and "WWW-Authenticate" in resp.headers:
                raise CanvasError("Canvas did not accept the access token.")
            if resp.status_code in (401, 403):
                raise CanvasError("no access")
            if resp.status_code == 404:
                raise CanvasError("not found")
            if not resp.ok:
                raise CanvasError(f"Canvas returned error {resp.status_code}")
            return resp
        raise CanvasError(error)

    def api(self, endpoint: str):
        return self._json(self.get(f"{self.url}/api/v1{endpoint}"))

    def api_list(self, endpoint: str, params: dict | None = None) -> Iterator[dict]:
        """Every item of a paginated list."""
        url: str | None = f"{self.url}/api/v1{endpoint}"
        query: dict | None = {**(params or {}), "per_page": 100}
        while url:
            resp = self.get(url, params=query)
            data = self._json(resp)
            if not isinstance(data, list):
                raise CanvasError("unexpected answer from Canvas")
            yield from data
            url = resp.links.get("next", {}).get("url")
            query = None  # the "next" link already contains the query

    @staticmethod
    def _json(resp: requests.Response):
        try:
            return resp.json()
        except ValueError:
            raise CanvasError("That address did not answer like a Canvas site.") from None

    def courses(self) -> list[dict]:
        """Courses the token can open, newest first."""
        found = self.api_list("/courses", {"include[]": "term"})
        courses = [
            {
                "id": c["id"],
                "name": c["name"],
                "code": c.get("course_code") or "",
                "term": (c.get("term") or {}).get("name") or "",
            }
            for c in found
            if c.get("name")  # courses closed by date have no name and cannot be opened
        ]
        return sorted(courses, key=lambda c: c["id"], reverse=True)


class CourseArchiver:
    """Downloads one course into its own folder. Safe to run again at any time."""

    def __init__(self, client: CanvasClient, output: Path, course: dict, report: Report):
        self.client = client
        self.course_id = course["id"]
        self.name = course["name"]
        self.report = report
        self.dir = self._course_dir(output)
        self.links: dict[str, set[str]] = {}
        self.wanted: dict[int, list[str]] = {}  # file id -> module folders ("" = no module)
        self.info: dict[int, dict] = {}
        self.html_paths: set[str] = set()
        self.state = self._load_state()

    def _course_dir(self, output: Path) -> Path:
        suffix = f" [{self.course_id}]"
        if output.is_dir():
            for entry in output.iterdir():
                if entry.is_dir() and entry.name.endswith(suffix):
                    return entry  # keeps working when the course was renamed
        return output / (safe_name(self.name, max_len=80) + suffix)

    def _load_state(self) -> dict[str, dict]:
        try:
            state = json.loads((self.dir / STATE_FILE).read_text("utf-8"))
            return state if isinstance(state, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        write_text(self.dir / STATE_FILE, json.dumps(self.state, indent=1, ensure_ascii=False))

    def run(self) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        try:
            self._collect_modules()
            self._collect_assignments()
            self._collect_course_files()
            self._download_files()
        finally:
            self._save_links()
            self._save_state()

    # --- finding out what there is -------------------------------------------------

    def _list(self, what: str, endpoint: str) -> list[dict]:
        try:
            return list(self.client.api_list(f"/courses/{self.course_id}{endpoint}"))
        except CanvasError as e:
            if str(e) in ("no access", "not found"):
                self.report.message(f"{self.name}: {what} are not available in this course")
            else:
                self.report.problem(self.name, what, str(e))
            return []

    def _want_file(self, file_id: int, module: str) -> None:
        modules = self.wanted.setdefault(file_id, [])
        if module not in modules:
            modules.append(module)

    def _add_links(self, module: str, urls: set[str]) -> None:
        if urls:
            self.links.setdefault(module, set()).update(urls)

    def _scan_html(self, module: str, body: str) -> None:
        self._add_links(module, extract_links(body))
        for url, file_id in _CANVAS_FILE.findall(body):
            if urljoin(self.client.url + "/", html.unescape(url)).startswith(self.client.url + "/"):
                self._want_file(int(file_id), module)

    def _collect_modules(self) -> None:
        for module in self._list("Modules", "/modules"):
            self.report.check_cancelled()
            folder = safe_name(module.get("name"), "Unnamed Module", 80)
            for item in self._list("Module items", f"/modules/{module['id']}/items"):
                self.report.check_cancelled()
                self._collect_item(folder, item)

    def _collect_item(self, module: str, item: dict) -> None:
        kind = (item.get("type") or "").lower()
        if kind == "file" and item.get("content_id"):
            self._want_file(item["content_id"], module)
        elif kind == "externalurl":
            url = item.get("external_url") or ""
            if is_external_link(url):
                self._add_links(module, {url})
        elif kind == "page" and item.get("page_url"):
            title = item.get("title") or item["page_url"]
            try:
                page = self.client.api(f"/courses/{self.course_id}/pages/{item['page_url']}")
            except CanvasError as e:
                self.report.problem(self.name, f"page {title}", str(e))
                return
            self._save_html(self.dir / "Pages" / module, title, page.get("body"), item["id"])
            self._scan_html(module, page.get("body") or "")

    def _collect_assignments(self) -> None:
        for item in self._list("Assignments", "/assignments"):
            self.report.check_cancelled()
            body = item.get("description")
            self._save_html(
                self.dir / "Assignments", item.get("name") or "Assignment", body, item["id"]
            )
            self._scan_html("Assignments", body or "")

    def _collect_course_files(self) -> None:
        for info in self._list("Files", "/files"):
            self.info[info["id"]] = info
            if info["id"] not in self.wanted:
                self._want_file(info["id"], "")

    # --- saving --------------------------------------------------------------------

    def _save_html(self, folder: Path, title: str, body: str | None, item_id: int) -> None:
        if not body:
            return
        name = safe_name(title, max_len=80)
        if str(folder / name).lower() in self.html_paths:
            name += f" [{item_id}]"
        self.html_paths.add(str(folder / name).lower())
        heading = html.escape(title)
        write_text(
            folder / f"{name}.html",
            '<!doctype html>\n<html><head><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="script-src \'none\'">'
            f'<base href="{html.escape(self.client.url)}/"><title>{heading}</title></head>\n'
            f"<body><h1>{heading}</h1>\n{body}\n</body></html>\n",
        )

    def _save_links(self) -> None:
        # Kept in the version 1 format and place: the Google Drive step reads these files.
        for module, urls in self.links.items():
            lines = [f"Links for: {module}", "=" * 70, "", *(f"{u}\n" for u in sorted(urls))]
            write_text(self.dir / "GoogleDrive_Links" / f"{module}.txt", "\n".join(lines))
            self.report.links += len(urls)

    def _download_files(self) -> None:
        for n, file_id in enumerate(sorted(self.wanted), 1):
            self.report.check_cancelled()
            self.report.current = f"{self.name} (file {n} of {len(self.wanted)})"
            name = f"file {file_id}"
            try:
                info = self.info.get(file_id) or self.client.api(f"/files/{file_id}")
                name = info.get("display_name") or info.get("filename") or name
                self._save_file(info, self.wanted[file_id])
            except requests.RequestException:
                self.report.problem(self.name, name, "the connection was lost, run again to retry")
            except (CanvasError, OSError) as e:
                self.report.problem(self.name, name, str(e))

    def _target(self, info: dict, module: str) -> Path:
        """Where a file belongs. Different files with the same name get their id added."""
        folder = self.dir / "Files" / module if module else self.dir / "Files"
        name = safe_name(info.get("display_name") or info.get("filename"), "file")
        taken = {rel.lower() for rel, entry in self.state.items() if entry.get("id") != info["id"]}
        if self._rel(folder / name).lower() in taken:
            name = with_suffix_text(name, f"[{info['id']}]")
        return folder / name

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.dir).as_posix()

    def _save_file(self, info: dict, modules: list[str]) -> None:
        version = info.get("modified_at") or info.get("updated_at") or ""
        saved: Path | None = None
        for module in modules:
            target = self._target(info, module)
            self._adopt_version_1_file(info, target)
            entry = self.state.get(self._rel(target))
            if target.exists() and entry and entry.get("version") == version:
                self.report.skipped += 1
                saved = saved or target
                continue
            if not info.get("url"):
                reason = info.get("lock_explanation") or "locked by the teacher"
                raise CanvasError(re.sub(r"<[^>]+>", "", reason))
            if saved:
                if target.exists():
                    keep_older_copy(target)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(saved, target)
            else:
                self._download(info["url"], target)
                self.report.downloaded += 1
                self.report.message(f"{self.name}: {target.name}", "ok")
                saved = target
            self._remember(info, target)

    def _remember(self, info: dict, target: Path) -> None:
        self.state[self._rel(target)] = {
            "id": info["id"],
            "version": info.get("modified_at") or info.get("updated_at") or "",
        }

    def _adopt_version_1_file(self, info: dict, target: Path) -> None:
        """Reuse complete files downloaded by version 1, which kept no record of them."""
        size = info.get("size")
        if size is None or self._rel(target) in self.state:
            return
        # Windows and macOS ignore case in file names, so compare without it.
        tracked = {rel.lower() for rel in self.state}
        raw = info.get("filename") or ""
        old_names = {target.name, safe_name(raw), safe_name(unquote_plus(raw))}
        for folder in (target.parent, self.dir / "Files"):
            for name in old_names:
                old = folder / name
                if self._rel(old).lower() in tracked or not old.is_file():
                    continue
                if old.stat().st_size == size and (old == target or not target.exists()):
                    target.parent.mkdir(parents=True, exist_ok=True)
                    old.rename(target)
                    self._remember(info, target)
                    return

    def _download(self, url: str, target: Path) -> None:
        with self.client.get(url, stream=True) as resp:
            expected = None
            if "Content-Encoding" not in resp.headers and "Content-Length" in resp.headers:
                expected = int(resp.headers["Content-Length"])

            def chunks() -> Iterator[bytes]:
                for chunk in resp.iter_content(64 * 1024):
                    self.report.check_cancelled()
                    yield chunk

            new = target.with_name(target.name + ".new")
            write_stream(new, chunks(), expected)
        if target.exists():
            keep_older_copy(target)
        new.replace(target)


def archive_courses(
    client: CanvasClient, output: Path, courses: list[dict], report: Report
) -> None:
    report.total = len(courses)
    for course in courses:
        report.check_cancelled()
        report.current = course["name"]
        report.message(f"Archiving {course['name']}")
        try:
            CourseArchiver(client, output, course, report).run()
        except (CanvasError, OSError, requests.RequestException) as e:
            report.problem(course["name"], "course", str(e))
        report.done += 1
