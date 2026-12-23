import json

import pytest
import requests

from canvas_archiver import gdrive
from canvas_archiver.report import Report

ID_A = "A" * 33
ID_B = "B" * 33


class FakeResponse:
    def __init__(self, status=200, data=None, content=b"", text=""):
        self.status_code = status
        self.ok = status < 400
        self.data = data
        self.content = content
        self.text = text

    def json(self):
        return self.data

    def iter_content(self, size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class FakeDrive:
    def __init__(self):
        self.meta = {}
        self.content = {}
        self.error = {}
        self.calls = []

    def get(self, url, params, **kwargs):
        self.calls.append((url, params))
        file_id = url.removeprefix(gdrive.API + "/").removesuffix("/export")
        if file_id in self.error:
            return FakeResponse(*self.error[file_id])
        if "fields" in params:
            return FakeResponse(data=self.meta[file_id])
        return FakeResponse(content=self.content[file_id])


def add_links(archive, course, module, *ids):
    folder = archive / course / "GoogleDrive_Links"
    folder.mkdir(parents=True, exist_ok=True)
    lines = [f"https://drive.google.com/file/d/{i}/view" for i in ids]
    (folder / f"{module}.txt").write_text("\n\n".join(lines), "utf-8")


def run(archive, drive):
    report = Report()
    gdrive.DriveDownloader(archive, drive, report).run(gdrive.find_links(archive))
    return report


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (f"https://docs.google.com/document/d/{ID_A}/edit", ID_A),
        (f"https://docs.google.com/document/d/{ID_A}", ID_A),
        (f"https://drive.google.com/open?usp=x&id={ID_A}", ID_A),
        ("https://youtu.be/abc", None),
    ],
)
def test_extract_file_id(url, expected):
    assert gdrive.extract_file_id(url) == expected


def test_download_export_and_rerun(tmp_path):
    drive = FakeDrive()
    drive.meta[ID_A] = {"name": "Notes", "mimeType": "application/vnd.google-apps.document"}
    drive.content[ID_A] = b"docx"
    drive.meta[ID_B] = {"name": "a.zip", "mimeType": "application/zip", "size": "3"}
    drive.content[ID_B] = b"zip"
    add_links(tmp_path, "C [1]", "M1", ID_A, ID_B)
    add_links(tmp_path, "C [1]", "M2", ID_A)
    report = run(tmp_path, drive)
    assert (report.downloaded, report.problems) == (2, [])
    files = tmp_path / "C [1]" / "GoogleDrive_Files"
    assert (files / "M1" / "Notes.docx").read_bytes() == b"docx"
    assert (files / "M2" / "Notes.docx").read_bytes() == b"docx"
    assert (files / "M1" / "a.zip").read_bytes() == b"zip"
    assert run(tmp_path, drive).skipped == 2


def test_same_name_in_one_module_keeps_both(tmp_path):
    drive = FakeDrive()
    for file_id, content in ((ID_A, b"one"), (ID_B, b"three")):
        drive.meta[file_id] = {"name": "x.pdf", "mimeType": "application/pdf"}
        drive.content[file_id] = content
    add_links(tmp_path, "C [1]", "M", ID_A, ID_B)
    for _ in range(2):
        run(tmp_path, drive)
        found = (tmp_path / "C [1]" / "GoogleDrive_Files" / "M").iterdir()
        assert sorted(p.read_bytes() for p in found) == [b"one", b"three"]


def test_problems_are_explained_and_do_not_stop_the_rest(tmp_path):
    drive = FakeDrive()
    drive.error[ID_A] = (404,)
    drive.meta[ID_B] = {"name": "x.pdf", "mimeType": "application/pdf", "size": "10"}
    drive.content[ID_B] = b"short"
    add_links(tmp_path, "C [1]", "M", ID_A, ID_B)
    report = run(tmp_path, drive)
    assert "not shared" in report.problems[0].reason
    assert "incomplete" in report.problems[1].reason
    assert report.done == 2


def test_connection_errors_are_retried(tmp_path):
    drive = FakeDrive()
    drive.get = lambda *a, **k: (_ for _ in ()).throw(requests.ConnectionError())
    add_links(tmp_path, "C [1]", "M", ID_A)
    assert "could not connect" in run(tmp_path, drive).problems[0].reason


def test_client_config_is_checked_and_kept_outside_the_archive(tmp_path):
    with pytest.raises(gdrive.DriveError):
        gdrive.save_client_config('{"web": {}}')
    assert gdrive.find_client_config(tmp_path) is None
    gdrive.save_client_config(json.dumps({"installed": {"client_id": "x"}}))
    assert gdrive.find_client_config(tmp_path).parent == gdrive.config_dir()
