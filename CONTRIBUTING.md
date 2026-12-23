# Contributing

Thank you for helping! Bug reports, documentation and code are all welcome. For a large
change, open an issue first so nobody does work twice.

## How a change gets released

```
your branch  ->  pull request to dev  ->  pull request to main  ->  release
                 (tests + review)         (owner approves)          (automatic)
```

1. Fork the repository, and create a branch from `dev`, for example `fix/empty-folder`.
2. Make your change, with a test.
3. Open a pull request **to `dev`**. The maintainers are notified automatically.
4. When the checks pass and a maintainer approves, it is merged into `dev`.
5. A pull request from `dev` to `main` opens by itself. Only the owner can merge that one.

## Set up

You need Python 3.10 or newer.

```bash
git clone https://github.com/YOUR-NAME/canvas-archiver.git
cd canvas-archiver
git switch dev
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

| Command | What it does |
|---|---|
| `python -m canvas_archiver` | Start the app |
| `pytest` | Run the tests |
| `ruff check . && ruff format .` | Check and format the code |

## Where things are

| File in `src/canvas_archiver/` | Purpose |
|---|---|
| `canvas.py` | Canvas API and downloading a course |
| `gdrive.py` | Google Drive files |
| `app.py`, `web/` | The browser UI |
| `localapp.py` | Local web server and background jobs |
| `cli.py` | Command line |

Tests run against a fake Canvas site in `tests/conftest.py`, so you do not need an account.

## For maintainers

- **Release:** on `dev`, change `__version__` in `src/canvas_archiver/__init__.py` and add a section
  with the same version to `CHANGELOG.md`. After the merge to `main`, the release is built
  and published automatically.
- **New maintainer:** give them *Write* access in the repository settings and add them to
  `.github/CODEOWNERS`. Only the owner can merge to `main`.
