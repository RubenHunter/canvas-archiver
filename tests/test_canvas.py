import pytest
from conftest import TOKEN

from canvas_archiver.canvas import (
    CanvasClient,
    CanvasError,
    archive_courses,
    extract_links,
    normalize_url,
)
from canvas_archiver.report import Report


def archive(canvas, out):
    report = Report()
    client = CanvasClient(canvas.url, TOKEN)
    archive_courses(client, out, client.courses(), report)
    return report


def tree(out):
    return {
        p.relative_to(out).as_posix(): p.read_bytes()
        for p in out.rglob("*")
        if p.is_file() and p.name != ".canvas-archiver.json"
    }


def module(canvas, name, *items, module_id=10):
    canvas.routes["/courses/1/modules"].append({"id": module_id, "name": name})
    canvas.routes[f"/courses/1/modules/{module_id}/items"] = list(items)


def file_item(file_id):
    return {"id": 900 + file_id, "type": "File", "content_id": file_id}


ROOT = "Databases [1]"


def test_module_file_is_not_duplicated_by_a_second_run(canvas, tmp_path):
    canvas.routes["/courses/1/files"].append(canvas.add_file(5, "week 1.pdf", b"hello"))
    module(canvas, "Week 1", file_item(5))
    assert archive(canvas, tmp_path).downloaded == 1
    second = archive(canvas, tmp_path)
    assert (second.downloaded, second.skipped, second.problems) == (0, 1, [])
    assert tree(tmp_path) == {f"{ROOT}/Files/Week 1/week 1.pdf": b"hello"}


def test_different_files_with_the_same_name_are_both_kept(canvas, tmp_path):
    canvas.routes["/courses/1/files"] += [
        canvas.add_file(5, "slides.pdf", b"one"),
        canvas.add_file(6, "Slides.pdf", b"two"),
    ]
    for _ in range(2):
        archive(canvas, tmp_path)
        assert tree(tmp_path) == {
            f"{ROOT}/Files/slides.pdf": b"one",
            f"{ROOT}/Files/Slides [6].pdf": b"two",
        }


def test_interrupted_download_is_reported_and_retried(canvas, tmp_path):
    canvas.routes["/courses/1/files"].append(canvas.add_file(5, "a.pdf", b"complete"))
    canvas.truncate.add(5)
    report = archive(canvas, tmp_path)
    assert [p.name for p in report.problems] == ["a.pdf"]
    assert tree(tmp_path) == {}
    canvas.truncate.clear()
    archive(canvas, tmp_path)
    assert tree(tmp_path) == {f"{ROOT}/Files/a.pdf": b"complete"}


def test_changed_file_is_updated_and_the_old_one_is_kept(canvas, tmp_path):
    info = canvas.add_file(5, "a.pdf", b"old")
    canvas.routes["/courses/1/files"].append(info)
    archive(canvas, tmp_path)
    info["modified_at"] = "2026-02-02T00:00:00Z"
    canvas.contents[5] = b"new!"
    archive(canvas, tmp_path)
    assert tree(tmp_path) == {
        f"{ROOT}/Files/a.pdf": b"new!",
        f"{ROOT}/Files/a (older copy).pdf": b"old",
    }


def test_version_1_archive_is_continued(canvas, tmp_path):
    canvas.routes["/courses/1/files"] += [
        canvas.add_file(5, "my file.pdf", b"complete"),
        canvas.add_file(6, "broken.pdf", b"complete"),
    ]
    module(canvas, "Week 1", file_item(5))
    files = tmp_path / ROOT / "Files"
    files.mkdir(parents=True)
    (files / "my+file.pdf").write_bytes(b"complete")
    (files / "broken.pdf").write_bytes(b"comp")
    report = archive(canvas, tmp_path)
    assert (report.downloaded, report.skipped) == (1, 1)
    assert tree(tmp_path) == {
        f"{ROOT}/Files/Week 1/my file.pdf": b"complete",
        f"{ROOT}/Files/broken.pdf": b"complete",
        f"{ROOT}/Files/broken (older copy).pdf": b"comp",
    }


def test_file_in_two_modules_is_downloaded_once(canvas, tmp_path):
    canvas.add_file(5, "a.pdf", b"x")
    module(canvas, "One", file_item(5), module_id=10)
    module(canvas, "Two", file_item(5), module_id=11)
    assert archive(canvas, tmp_path).downloaded == 1
    assert set(tree(tmp_path)) == {f"{ROOT}/Files/One/a.pdf", f"{ROOT}/Files/Two/a.pdf"}


def test_pages_and_the_files_and_links_inside_them(canvas, tmp_path):
    canvas.add_file(5, "a.pdf", b"x")
    del canvas.routes["/courses/1/files"]  # the Files tab is often hidden
    module(canvas, "Week 1", {"id": 1, "type": "Page", "title": "Intro", "page_url": "intro"})
    canvas.routes["/courses/1/pages/intro"] = {
        "body": f'<a href="{canvas.url}/courses/1/files/5?wrap=1">f</a>'
        '<a href="https://evil.example/files/6">no</a>'
        '<a href="https://drive.google.com/open?x=1&amp;id=abc">g</a>'
    }
    report = archive(canvas, tmp_path)
    assert report.problems == []
    saved = tree(tmp_path)
    assert saved[f"{ROOT}/Files/Week 1/a.pdf"] == b"x"
    assert b"<h1>Intro</h1>" in saved[f"{ROOT}/Pages/Week 1/Intro.html"]
    links = saved[f"{ROOT}/GoogleDrive_Links/Week 1.txt"].decode()
    assert "https://drive.google.com/open?x=1&id=abc\n" in links


def test_assignments_with_the_same_name_are_both_kept(canvas, tmp_path):
    canvas.routes["/courses/1/assignments"] = [
        {"id": 1, "name": "Task", "description": "first"},
        {"id": 2, "name": "Task", "description": "second"},
    ]
    archive(canvas, tmp_path)
    assert set(tree(tmp_path)) == {
        f"{ROOT}/Assignments/Task.html",
        f"{ROOT}/Assignments/Task [2].html",
    }


def test_locked_file_is_reported(canvas, tmp_path):
    canvas.routes["/courses/1/files"].append(canvas.add_file(5, "exam.pdf", b"x", url=""))
    report = archive(canvas, tmp_path)
    assert report.problems[0].reason == "locked by the teacher"


def test_names_from_canvas_cannot_leave_the_archive(canvas, tmp_path):
    canvas.routes["/courses/1/files"].append(canvas.add_file(5, "..\\..\\evil.txt", b"x"))
    canvas.add_file(6, "../../evil.txt", b"y")
    module(canvas, "..", file_item(6))
    out = tmp_path / "out"
    archive(canvas, out)
    assert [p.name for p in tmp_path.iterdir()] == ["out"]
    assert [p.name for p in out.iterdir()] == [ROOT]
    assert len(tree(out)) == 2


def test_lists_are_read_past_the_first_page(canvas):
    canvas.page_size = 2
    canvas.routes["/courses"] = [{"id": n, "name": f"C{n}"} for n in range(1, 6)]
    courses = CanvasClient(canvas.url, TOKEN).courses()
    assert [c["id"] for c in courses] == [5, 4, 3, 2, 1]


def test_busy_server_is_retried(canvas):
    canvas.fail_once.add("/api/v1/courses")
    assert len(CanvasClient(canvas.url, TOKEN).courses()) == 1


def test_wrong_token_is_explained(canvas):
    with pytest.raises(CanvasError, match="did not accept"):
        CanvasClient(canvas.url, "bad").courses()


def test_token_is_not_sent_to_other_sites(canvas):
    client = CanvasClient("https://canvas.example", TOKEN)
    canvas.contents[5] = b"x"
    client.get(f"{canvas.url}/files/5/download")
    assert canvas.requests == [("/files/5/download", None)]


def test_normalize_url():
    assert normalize_url(" canvas.kdg.be/courses/1 ") == "https://canvas.kdg.be"
    with pytest.raises(CanvasError):
        normalize_url("http://canvas.kdg.be")


def test_extract_links_only_accepts_known_sites():
    body = "https://youtu.be/x). https://docs.google.com.evil.example/a https://notyoutube.com/b"
    assert extract_links(body) == {"https://youtu.be/x"}
