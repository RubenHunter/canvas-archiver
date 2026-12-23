import threading

import pytest
import requests
from conftest import TOKEN

from canvas_archiver import cli
from canvas_archiver.app import CanvasApp, self_test
from canvas_archiver.files import safe_name


@pytest.fixture
def ui():
    app = CanvasApp().app
    threading.Thread(target=app.server.serve_forever, daemon=True).start()

    def call(name, body=None, **headers):
        return requests.post(
            f"http://127.0.0.1:{app.port}/api/{name}",
            json=body or {},
            headers={"X-App-Secret": app.secret, **headers},
            timeout=10,
        )

    call.app = app
    yield call
    app.server.shutdown()
    app.server.server_close()


def test_whole_flow(ui, canvas, tmp_path):
    canvas.routes["/courses/1/files"].append(canvas.add_file(5, "a.pdf", b"x"))
    found = ui("connect", {"url": canvas.url, "token": TOKEN}).json()
    assert [c["name"] for c in found["courses"]] == ["Databases"]
    assert ui("archive", {"folder": str(tmp_path), "courses": [1]}).ok
    ui.app.job.thread.join(timeout=10)
    job = ui("job").json()
    assert (job["state"], job["downloaded"], job["problems"]) == ("done", 1, [])
    assert (tmp_path / "Databases [1]" / "Files" / "a.pdf").exists()


def test_other_websites_are_refused(ui):
    assert ui("start", **{"X-App-Secret": "wrong"}).status_code == 403
    assert ui("start", **{"Host": "evil.example"}).status_code == 403
    page = f"http://127.0.0.1:{ui.app.port}/"
    assert requests.get(page, headers={"Host": "evil.example"}, timeout=5).status_code == 404
    assert requests.get(page + "..%2fapp.py", timeout=5).status_code == 404


def test_errors_are_readable(ui, canvas):
    answer = ui("connect", {"url": canvas.url, "token": "bad"})
    assert answer.status_code == 400
    assert "did not accept" in answer.json()["error"]
    assert ui("archive", {"folder": "relative"}).status_code == 400


def test_folder_picker(ui, tmp_path):
    (tmp_path / "b").mkdir()
    (tmp_path / "file.txt").touch()
    found = ui("folders", {"path": str(tmp_path / "missing")}).json()
    assert [f["name"] for f in found["folders"]] == ["b"]


def test_self_test():
    assert self_test() == 0


def test_command_line_reads_token_from_environment(canvas, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CANVAS_API_KEY", TOKEN)
    out = str(tmp_path)
    assert cli.archive_main(["--canvas-url", canvas.url, "--output", out]) == 0
    assert cli.archive_main(["--canvas-url", canvas.url, "--output", out, "--list"]) == 0
    assert "Databases" in capsys.readouterr().out
    assert cli.archive_main(["--canvas-url", canvas.url, "--api-key", "bad"]) == 2


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("a/b:c", "a_b_c"),
        ("..", "untitled"),
        ("dots. .", "dots"),
        ("CON.txt", "_CON.txt"),
        ("x" * 200 + ".pdf", "x" * 116 + ".pdf"),
        (None, "untitled"),
    ],
)
def test_safe_name(name, expected):
    assert safe_name(name) == expected
