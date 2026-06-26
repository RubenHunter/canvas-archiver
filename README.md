# Canvas Tools

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

Archive all your Canvas LMS courses — files, Google Drive links, and Google Drive content — with module-level organization.

- [Quick Start](#quick-start)
- [Canvas API Token](#canvas-api-token)
- [Google Drive Setup](#google-drive-setup) (optional)
- [Usage](#usage)
- [Output Structure](#output-structure)
- [License](#license)

---

## Quick Start

### Installation

```bash
# Clone the repo
git clone https://github.com/RubenHunter/canvas-archiver.git
cd canvas-archiver

# Create virtual environment and install dependencies
python3 -m venv .venv
.venv/bin/pip install requests google-api-python-client google-auth-oauthlib google-auth-httplib2
```

Or install via pip:
```bash
pip install git+https://github.com/RubenHunter/canvas-archiver.git
```

### Configuring Output Directory

By default, archives are saved to `./archive` in your current directory. Change this with the `--output` flag:

```bash
# Canvas archiver
.venv/bin/python canvas_archiver.py --api-key TOKEN --output ~/Documents/CanvasBackup

# Google Drive downloader (must point to same directory)
.venv/bin/python gdrive_downloader.py --dir ~/Documents/CanvasBackup
```

Both tools must use the same output directory so the Drive downloader can find the links extracted by the Canvas archiver.

### Usage

**Minimal** (Canvas files + link extraction only):
```bash
.venv/bin/python canvas_archiver.py --api-key YOUR_CANVAS_TOKEN
```

**Full** (also download Google Drive content):
```bash
# 1. Do the Google Drive Setup below first, get credentials.json
# 2. Run
.venv/bin/python canvas_archiver.py --api-key YOUR_CANVAS_TOKEN
.venv/bin/python gdrive_downloader.py
```

**Custom output directory** (default is `./archive`):
```bash
.venv/bin/python canvas_archiver.py --api-key YOUR_CANVAS_TOKEN --output ~/MyArchive
.venv/bin/python gdrive_downloader.py --dir ~/MyArchive
```

---

## Canvas API Token

1. Log into Canvas → **Account** (top-left avatar) → **Settings**
2. Scroll to **Approved Integrations** → **New Access Token**
3. Set purpose (anything, e.g. "archive") → **Generate Token**
4. Copy the long string — you won't see it again

Default Canvas URL is `https://canvas.kdg.be`. Override with:
```bash
.venv/bin/python canvas_archiver.py --canvas-url https://canvas.yourschool.edu --api-key TOKEN
```

---

## Google Drive Setup

Skip if you only want Canvas-hosted files and Google Drive link lists.

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Create a project (e.g. "canvas-archiver")
3. Go to **APIs & Services** → **Library** → search "Google Drive API" → **Enable**
4. Go to **Credentials** → **Create Credentials** → **OAuth client ID**
5. Configure consent screen:
   - User type: **External** → Create
   - App name: `Canvas Archiver`, email: yours → Save and Continue
   - Add scopes: search `drive.readonly`, check `../auth/drive.readonly` → Save and Continue
   - Test users: **Add Users** → your email → Save and Continue
6. Back to Credentials → **Create OAuth client ID** → **Desktop app** → Create
7. **Download JSON** → rename to `credentials.json` → place in this directory
8. First run opens browser for login — token cached as `token.pickle`

---

## Usage

### `canvas_archiver.py`

```
.venv/bin/python canvas_archiver.py \
  --api-key YOUR_CANVAS_TOKEN \
  --canvas-url https://canvas.yourschool.edu \
  --output ./archive
```

Downloads all Canvas files to `{Course}/Files/{Module}/` and extracts external links to `{Course}/GoogleDrive_Links/{Module}.txt`.

Re-run safe — skips already-downloaded files.

### `gdrive_downloader.py`

```
.venv/bin/python gdrive_downloader.py --dir ./archive
```

Downloads all Google Drive links found by `canvas_archiver.py`. Docs → `.docx`, Slides → `.pptx`, Sheets → `.xlsx`. Files deduplicated in `_shared_files/`, symlinked from `{Course}/GoogleDrive_Files/{Module}/`.

| Flag | Purpose |
|------|---------|
| `--dry-run` | Parse links, show summary, no downloads |
| `--force` | Re-download everything, ignore manifest |
| `--delay 1.0` | Seconds between API calls (default 0.5) |
| `--dir PATH` | Archive directory (default current dir) |

Re-run safe — manifest tracks downloaded files, skips on next run.

---

## Output Structure

```
archive/
├── {Course Name} [ID]/
│   ├── Files/
│   │   ├── Module 1/
│   │   │   └── lecture.pdf
│   │   └── Module 2/
│   │       └── slides.pdf
│   ├── GoogleDrive_Links/
│   │   └── Module 1.txt           ← extracted URLs
│   └── GoogleDrive_Files/
│       └── Module 1/
│           └── slides.pptx  →  ../../../../_shared_files/{id}/slides.pptx
└── _shared_files/                 ← deduplicated downloads (symlink targets)
```

Symlinks are relative — moving the entire `archive/` folder anywhere preserves them.

---

## License

[MIT](LICENSE)
