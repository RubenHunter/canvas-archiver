"""Progress reporting shared by the command line and the web UI."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field


class Cancelled(Exception):
    """Raised inside a running job when the user asks it to stop."""


@dataclass
class Problem:
    where: str
    name: str
    reason: str


@dataclass
class Report:
    """Counters and messages for one run.

    ``on_message`` receives ``(level, text)`` where level is info, ok, warn or error.
    """

    on_message: Callable[[str, str], None] = lambda level, text: None
    is_cancelled: Callable[[], bool] = lambda: False
    done: int = 0
    total: int = 0
    current: str = ""
    downloaded: int = 0
    skipped: int = 0
    links: int = 0
    problems: list[Problem] = field(default_factory=list)

    def message(self, text: str, level: str = "info") -> None:
        self.on_message(level, text)

    def problem(self, where: str, name: str, reason: str) -> None:
        self.problems.append(Problem(where, name, reason))
        self.message(f"{where}: {name}: {reason}", "warn")

    def check_cancelled(self) -> None:
        if self.is_cancelled():
            raise Cancelled

    def snapshot(self) -> dict:
        return {
            "done": self.done,
            "total": self.total,
            "current": self.current,
            "downloaded": self.downloaded,
            "skipped": self.skipped,
            "links": self.links,
            "problems": [asdict(p) for p in list(self.problems)],
        }
