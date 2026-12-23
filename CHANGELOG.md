# Changelog

## 2.0.0

### New

- An app with a browser UI: choose your courses, follow the progress, see what failed.
- Downloads for Windows, macOS and Linux that do not need Python.
- Pages and assignments are saved too, including the files linked inside them.
- `canvas-archive --list` and `--course ID` to archive only some courses.

### Fixed

- Interrupted downloads were kept as if they were complete.
- Different files with the same name in one course: only one was saved.
- Every new run downloaded duplicate copies of module files.
- Errors were hidden behind a check mark. They are now listed at the end.
- `CANVAS_API_KEY` was ignored.
- Installing with `pip install git+...` failed.

### Changed

- **Security:** the Google login is no longer saved inside the archive. If your archive
  contains `token.pickle`, delete it before you share the folder. You need to sign in again.
- `python canvas_archiver.py` is now `canvas-archive`, and `python gdrive_downloader.py` is
  now `canvas-gdrive`. Python 3.10 or newer is required.
- Existing archives keep working: run the new version on the same folder.

## 1.0.0

- First version.
