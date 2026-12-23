"""Filesystem helpers: safe names, and writes that never leave half a file behind."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from pathlib import Path

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.IGNORECASE)


def safe_name(name: str | None, fallback: str = "untitled", max_len: int = 120) -> str:
    """Return ``name`` as a file or folder name that works on Windows, macOS and Linux."""
    name = _BAD_CHARS.sub("_", name or "").strip().rstrip(". ")
    if not name:
        return fallback
    if _RESERVED.match(name):
        name = "_" + name
    if len(name) > max_len:
        stem, ext = os.path.splitext(name)
        if len(ext) > 12:
            stem, ext = name, ""
        name = stem[: max_len - len(ext)].rstrip(". ") + ext
    return name


def with_suffix_text(name: str, text: str) -> str:
    """``report.pdf`` + ``(2)`` -> ``report (2).pdf``"""
    stem, ext = os.path.splitext(name)
    return f"{stem} {text}{ext}"


def keep_older_copy(path: Path) -> None:
    """Rename an existing file so a new version can take its place. Nothing is deleted."""
    n = 1
    while True:
        text = "(older copy)" if n == 1 else f"(older copy {n})"
        target = path.with_name(with_suffix_text(path.name, text))
        if not target.exists():
            path.rename(target)
            return
        n += 1


def write_stream(path: Path, chunks: Iterable[bytes], expected_size: int | None = None) -> int:
    """Write ``chunks`` to ``path``, which only appears once every byte has arrived."""
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    size = 0
    try:
        with open(part, "wb") as f:
            for chunk in chunks:
                f.write(chunk)
                size += len(chunk)
        if expected_size is not None and size != expected_size:
            raise OSError(f"incomplete download ({size} of {expected_size} bytes)")
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)
    return size


def write_text(path: Path, text: str) -> None:
    write_stream(path, [text.encode("utf-8")])


def write_private_text(path: Path, text: str) -> None:
    """Write a secret so that only the current user can read it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
