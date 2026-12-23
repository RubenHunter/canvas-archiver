"""A small fake Canvas site, so tests use real HTTP without a real account."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

TOKEN = "good-token"


class FakeCanvas:
    def __init__(self):
        self.files: dict[int, dict] = {}
        self.contents: dict[int, bytes] = {}
        self.routes: dict[str, object] = {}
        self.truncate: set[int] = set()
        self.fail_once: set[str] = set()
        self.requests: list[tuple[str, str | None]] = []
        self.page_size = 100
        app = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                app.handle(self)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add_file(self, file_id, name, content, **extra):
        self.contents[file_id] = content
        self.files[file_id] = {
            "id": file_id,
            "display_name": name,
            "filename": name.replace(" ", "+"),
            "size": len(content),
            "modified_at": "2026-01-01T00:00:00Z",
            "url": f"{self.url}/files/{file_id}/download?download_frd=1",
            **extra,
        }
        return self.files[file_id]

    def handle(self, req):
        path, _, query = req.path.partition("?")
        self.requests.append((path, req.headers.get("Authorization")))
        if path in self.fail_once:
            self.fail_once.discard(path)
            return self.reply(req, 503, b"{}")
        if path.endswith("/download"):
            file_id = int(path.split("/")[2])
            content = self.contents[file_id]
            req.send_response(200)
            req.send_header("Content-Length", str(len(content)))
            req.end_headers()
            req.wfile.write(content[:3] if file_id in self.truncate else content)
            return None
        if req.headers.get("Authorization") != f"Bearer {TOKEN}":
            return self.reply(req, 401, b"{}", {"WWW-Authenticate": "Bearer"})
        if path.startswith("/api/v1/files/"):
            info = self.files.get(int(path.rsplit("/", 1)[1]))
            return self.reply(req, 200 if info else 404, json.dumps(info).encode())
        data = self.routes.get(path.removeprefix("/api/v1"))
        if data is None:
            return self.reply(req, 404, b"{}")
        headers = {}
        if isinstance(data, list):
            page = int(query.split("page=")[-1]) if "&page=" in query else 1
            start = (page - 1) * self.page_size
            if start + self.page_size < len(data):
                link = f"{self.url}{path}?per_page=100&page={page + 1}"
                headers["Link"] = f'<{link}>; rel="next"'
            data = data[start : start + self.page_size]
        return self.reply(req, 200, json.dumps(data).encode(), headers)

    @staticmethod
    def reply(req, status, body, headers=None):
        req.send_response(status)
        for k, v in (headers or {}).items():
            req.send_header(k, v)
        req.send_header("Content-Length", str(len(body)))
        req.end_headers()
        req.wfile.write(body)


@pytest.fixture
def canvas():
    fake = FakeCanvas()
    fake.routes["/courses"] = [
        {"id": 1, "name": "Databases", "term": {"name": "2025-2026"}},
        {"id": 2, "access_restricted_by_date": True},
    ]
    for part in ("modules", "files", "assignments"):
        fake.routes[f"/courses/1/{part}"] = []
    yield fake
    fake.server.shutdown()
    fake.server.server_close()


@pytest.fixture(autouse=True)
def fast_and_isolated(monkeypatch, tmp_path_factory):
    monkeypatch.setattr("time.sleep", lambda s: None)
    config = tmp_path_factory.mktemp("config")
    monkeypatch.setenv("APPDATA", str(config))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(config))
    monkeypatch.delenv("CANVAS_API_KEY", raising=False)
