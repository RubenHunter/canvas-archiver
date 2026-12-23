# Canvas Archiver

[![CI](https://github.com/RubenHunter/canvas-archiver/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/RubenHunter/canvas-archiver/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/RubenHunter/canvas-archiver)](https://github.com/RubenHunter/canvas-archiver/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Keep your Canvas courses after you lose access. Canvas Archiver saves files, pages,
assignments and linked Google Drive files to your own computer.

![Choosing which courses to save](docs/screenshot.png)

## Download

| | |
|---|---|
| Windows | [CanvasArchiver-Windows.exe](https://github.com/RubenHunter/canvas-archiver/releases/latest/download/CanvasArchiver-Windows.exe) |
| macOS (Apple silicon) | [CanvasArchiver-macOS.zip](https://github.com/RubenHunter/canvas-archiver/releases/latest/download/CanvasArchiver-macOS.zip) |
| Linux | [CanvasArchiver-Linux.tar.gz](https://github.com/RubenHunter/canvas-archiver/releases/latest/download/CanvasArchiver-Linux.tar.gz) |

Open it, and the app appears in your browser. Everything stays on your computer.

The apps are not signed, because certificates cost money. Your computer will warn you the
first time. On Windows, choose **More info**, then **Run anyway**. On macOS, open
**System Settings → Privacy & Security** and choose **Open Anyway**. You can check a
download against `SHA256SUMS.txt` in the release.

## Use it

1. Create an access token in Canvas: **Account → Settings → New Access Token**.
2. Enter your school's Canvas address and the token.
3. Choose your courses and a folder, and start the download.
4. Optional: continue to Google Drive to save linked Docs, Slides, Sheets and files. The app
   guides you through the one-time Google setup.

Run it again on the same folder to get only new and changed files. When a teacher replaces a
file, your old version is kept as `name (older copy)`.

**What is not saved:** quizzes, grades, discussions, announcements, your submissions, and
files in Google Drive folder links. Only archive material you are allowed to keep.

## What you get

```
Canvas archive/
├── Databases [1234]/
│   ├── Files/Week 1/slides.pdf
│   ├── Pages/Week 1/Introduction.html
│   ├── Assignments/Project.html
│   ├── GoogleDrive_Links/Week 1.txt      links to Google and videos
│   └── GoogleDrive_Files/Week 1/notes.docx
└── _shared_files/                        Google files, stored once
```

On macOS and Linux, `GoogleDrive_Files` contains links to `_shared_files`, so keep the
whole folder together when you move it.

## Command line

With Python 3.10 or newer:

```bash
pip install git+https://github.com/RubenHunter/canvas-archiver.git@main

canvas-archiver                                         # the app
canvas-archive --canvas-url https://canvas.school.edu --list
canvas-archive --canvas-url https://canvas.school.edu --course 1234 --output archive
canvas-gdrive --dir archive                             # after canvas-archive
```

Set the `CANVAS_API_KEY` environment variable, or type the token when asked. For
`canvas-gdrive`, do the Google setup in the app once, or put your `credentials.json` in the
folder where you run the command.

## Contributing

Ideas, bug reports and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

This project is not affiliated with Instructure or Google.
