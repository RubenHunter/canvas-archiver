"""A tiny web server for a UI that only the person at this computer can use.

Any website open in the browser can send requests to localhost, so every API call must
carry a secret that is created at startup, and the Host header must be a local address.
"""

from __future__ import annotations

import json
import os
import secrets
import string
import sys
import threading
import time
import traceback
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}
MAX_BODY = 1024 * 1024
IDLE_SECONDS = 15 * 60


class UserError(Exception):
    """An error whose text is shown to the user as is."""


class Job:
    """One long-running task in a background thread."""

    def __init__(self, kind: str, target: Callable[[Job], None]):
        self.kind = kind
        self.state = "running"
        self.error = ""
        self.messages: list[tuple[str, str]] = []
        self.snapshot: Callable[[], dict] = dict
        self._cancel = threading.Event()
        self._target = target
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            self._target(self)
            state = "done"
        except Exception as e:
            if self._cancel.is_set():
                state = "cancelled"
            else:
                state = "failed"
                self.error = str(e) or type(e).__name__
                traceback.print_exc()
        self.state = state

    def log(self, level: str, text: str) -> None:
        self.messages.append((level, text))

    def cancel(self) -> None:
        self._cancel.set()

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def status(self, since: int = 0) -> dict:
        state = self.state  # read first, so "done" always comes with the final numbers
        return {
            "kind": self.kind,
            "state": state,
            "error": self.error,
            "messages": self.messages[since:],
            "next": max(since, len(self.messages)),
            **self.snapshot(),
        }


class LocalApp:
    """Routes ``POST /api/<name>`` to ``handlers[name](body)`` and serves static files."""

    def __init__(self, package: str, handlers: dict[str, Callable[[dict], object]]):
        self.web = files(package) / "web"
        self.secret = secrets.token_urlsafe(32)
        self.job: Job | None = None
        self.last_seen = time.monotonic()
        self.handlers = {
            "job": self._job_status,
            "cancel": self._cancel,
            "folders": list_folders,
            "quit": self._quit,
            **handlers,
        }
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler_class())
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]

    @property
    def url(self) -> str:
        # The part after # is never sent over the network or written to a log.
        return f"http://127.0.0.1:{self.port}/#{self.secret}"

    def start_job(self, kind: str, target: Callable[[Job], None]) -> dict:
        if self.job and self.job.state == "running":
            raise UserError("Something is still running. Wait for it, or press Stop first.")
        self.job = Job(kind, target)
        self.job.thread.start()
        return {}

    def _job_status(self, body: dict) -> dict:
        return self.job.status(int(body.get("since", 0))) if self.job else {"state": "none"}

    def _cancel(self, body: dict) -> dict:
        if self.job:
            self.job.cancel()
        return {}

    def _quit(self, body: dict) -> dict:
        threading.Timer(0.3, self.server.shutdown).start()
        return {}

    def _stop_when_idle(self) -> None:
        """Closed browser tabs cannot tell us they are gone, so stop after a quiet period."""
        while True:
            time.sleep(30)
            busy = self.job is not None and self.job.state == "running"
            if not busy and time.monotonic() - self.last_seen > IDLE_SECONDS:
                self.server.shutdown()
                return

    def serve(self, open_browser: bool = True) -> None:
        print(f"Open this address in your browser if it does not open by itself:\n{self.url}")
        print("Press Ctrl+C to stop.", flush=True)
        threading.Thread(target=self._stop_when_idle, daemon=True).start()
        if open_browser:
            threading.Thread(target=webbrowser.open, args=(self.url,), daemon=True).start()
        try:
            self.server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if self.job:
                self.job.cancel()
                self.job.thread.join(timeout=10)
            self.server.server_close()

    def _handler_class(app) -> type[BaseHTTPRequestHandler]:
        class Handler(BaseHTTPRequestHandler):
            timeout = 60

            def log_message(self, *args) -> None:
                pass

            def _local(self) -> bool:
                allowed = (f"127.0.0.1:{app.port}", f"localhost:{app.port}")
                return self.headers.get("Host") in allowed

            def _send(self, status: int, content: bytes, content_type: str) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                    "connect-src 'self'; base-uri 'none'; form-action 'none'; "
                    "frame-ancestors 'none'",
                )
                self.end_headers()
                self.wfile.write(content)

            def _json(self, status: int, data: object) -> None:
                self._send(status, json.dumps(data).encode(), "application/json")

            def do_GET(self) -> None:
                name = self.path.split("?")[0].lstrip("/") or "index.html"
                content_type = CONTENT_TYPES.get(Path(name).suffix)
                if not self._local() or "/" in name or "\\" in name or content_type is None:
                    return self._send(404, b"Not found", "text/plain")
                try:
                    content = (app.web / name).read_bytes()
                except OSError:
                    return self._send(404, b"Not found", "text/plain")
                self._send(200, content, content_type)

            def do_POST(self) -> None:
                given = self.headers.get("X-App-Secret", "").encode("utf-8", "replace")
                if not self._local() or not secrets.compare_digest(given, app.secret.encode()):
                    return self._json(403, {"error": "Close this tab and start the app again."})
                app.last_seen = time.monotonic()
                handler = app.handlers.get(self.path.removeprefix("/api/"))
                if handler is None:
                    return self._json(404, {"error": "Unknown action"})
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    if not 0 <= length <= MAX_BODY:
                        raise UserError("That is too large.")
                    body = json.loads(self.rfile.read(length) or b"{}")
                    if not isinstance(body, dict):
                        raise UserError("Invalid request")
                    result = handler(body)
                except UserError as e:
                    return self._json(400, {"error": str(e)})
                except Exception as e:
                    traceback.print_exc()
                    return self._json(500, {"error": f"Unexpected problem: {e}"})
                self._json(200, result)

        return Handler


def list_folders(body: dict) -> dict:
    """Contents of a folder for the folder picker (browsers do not reveal real paths)."""
    path = Path(body.get("path") or Path.home()).expanduser()
    while not path.is_dir() and path != path.parent:
        path = path.parent
    path = path.resolve()
    try:
        names = [e.name for e in os.scandir(path) if not e.name.startswith(".") and e.is_dir()]
    except OSError:
        raise UserError("You do not have access to that folder.") from None
    drives = []
    if os.name == "nt":
        drives = [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]
    return {
        "path": str(path),
        "parent": str(path.parent) if path != path.parent else None,
        "folders": [{"name": n, "path": str(path / n)} for n in sorted(names, key=str.lower)],
        "drives": drives,
    }


def chosen_folder(body: dict, key: str) -> Path:
    text = str(body.get(key) or "").strip().strip('"')
    path = Path(text).expanduser()
    if not text or not path.is_absolute():
        raise UserError("Choose a folder first.")
    return path


def open_folder(path: Path) -> None:
    if not path.is_dir():
        raise UserError("That folder does not exist yet.")
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606
    else:
        webbrowser.open(path.as_uri())


def fix_missing_console() -> None:
    """Windowed apps have no console: printing would crash without this."""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")  # noqa: SIM115
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")  # noqa: SIM115
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
