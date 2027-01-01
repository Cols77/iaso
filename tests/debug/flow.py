"""INT-184 helpers: one case through ``selfdebug.fix`` with every agent scripted and git real.
``Flow`` runs a case and keeps what each stage was given; ``landed_fix`` puts a fix in main."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from debug.staged import CAUSE, NO_CHECK, OK, Fixer, Stage, diagnosis
from debug.test_selffix import CASE, Judge, _git

from iaso import debug, links, selfdebug
from iaso.api import open_core
from iaso.understand.repin import Meaning

GOOD = "def add(a, b):\n    return a + b\n"
CHECK_TEST = "tests/test_check.py::test_adds"
CHECK_TEXT = "from iaso.calc import add\n\n\ndef test_adds():\n    assert add(1, 2) == 3\n"
FINDS = {"test": CHECK_TEST, "why": "it adds two numbers"}


def leaves_test(wt: Path) -> None:
    (wt / "tests").mkdir(exist_ok=True)
    (wt / "tests" / "test_check.py").write_text(CHECK_TEXT, "utf-8")


class Reads:
    """A test run: every test passes unless the copy's calc.py still holds the defect."""

    def __init__(self, flow: Flow) -> None:
        self.flow, self.calls = flow, []

    def __call__(self, paths: list[str]) -> tuple[bool, str]:
        self.calls.append(list(paths))
        calc = self.flow.wt / "src" / "iaso" / "calc.py"
        if not calc.exists():
            return False, links.Said("no module", other=True)
        ok = "BUG" not in calc.read_text("utf-8")
        return ok, "passed" if ok else "failed: the defect"


class Flow:
    """``run()`` takes the case as far as it goes; ``trail`` names the stages that ran."""

    def __init__(self, repo: Path, *steps: Any, case: str = CASE, check: Any = None,
                 diagnoses: list[Any] | None = None, reviews: list[Any] | None = None) -> None:
        self.repo, self.case, self.trail = repo, case, []
        self.fixer = Fixer(self.trail, *steps)
        self.check = Stage("check", [check or NO_CHECK], self.trail,
                           effect=leaves_test if check is FINDS else None)
        self.diagnoser = Stage("diagnosis", diagnoses or [diagnosis(CAUSE)], self.trail)
        self.reviewer = Stage("review", reviews or [OK], self.trail)
        self.runner = Reads(self)

    @property
    def wt(self) -> Path:
        return self.repo / ".iaso" / "wt" / f"debug-{selfdebug._slug(self.case)}"

    @property
    def row(self) -> dict[str, Any]:
        return next(c for c in debug.all_cases(self.repo) if c["id"] == self.case)

    @property
    def ran(self) -> list[str]:
        return [name for name, _ in self.trail]

    def run(self, **kw: Any) -> selfdebug.Outcome:
        return selfdebug.fix(
            open_core(self.repo), self.row, fixer=self.fixer, checker=self.check,
            diagnoser=self.diagnoser, reviewer=self.reviewer, runner=self.runner,
            judge=Judge(Meaning(True, "same", 0.9)), **kw)


def owner_asked(repo: Path, session: str) -> list[str]:
    """What ``session`` is told at its next turn to ask the owner about a case's behaviour."""
    from iaso.boundary import landing

    return [t for k, t in landing.lines(repo, session=session) if k.startswith("behaviour:")]


def commit(repo: Path, path: str, text: str, message: str) -> str:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    (repo / path).write_text(text, "utf-8")
    _git(repo, "add", path)
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()
