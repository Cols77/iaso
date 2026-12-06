# ruff: noqa: F811
"""SR-389: only a failure the change causes fails a self-fix round and retries it one level up. A
covering test that passes on its own, or fails without the change too, and a covering run that
ends at the time limit, are the environment's; the sparse work copy's own log entries break
nothing. Fixer, runner and judge are scripted, git is real, no model is called."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.staged import ok_stages
from debug.test_selffix import (  # noqa: F401 - fixtures
    BRANCH,
    CASE,
    TEST,
    Fixer,
    Judge,
    _git,
    _state,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import debug, selfdebug
from iaso.api import open_core
from iaso.contracts import is_infra
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-389")

BUSY = "tests/test_busy.py::test_budget"          # fails only beside the others
BROKEN = "tests/test_old.py::test_was_broken"     # fails with and without the change
HARMED = "tests/test_other.py::test_harmed"       # fails only with the change


class Covering:
    """The named test follows the defect; the covering run (source paths) says ``said``, in
    turn; each test it names then follows its own rule when run alone."""

    def __init__(self, fixer: Fixer, *said: str) -> None:
        self.fixer, self.said, self.runs = fixer, list(said), 0

    def __call__(self, paths):
        fixed = "BUG" not in (self.fixer.wt / "src" / "iaso" / "calc.py").read_text("utf-8")
        if paths[0].startswith("src/"):
            said = self.said[min(self.runs, len(self.said) - 1)]
            self.runs += 1
            return said == "passed", said
        ok = {TEST: fixed, BUSY: True, BROKEN: False, HARMED: not fixed}[paths[0]]
        return ok, "passed" if ok else "failed"


def _fix(repo: Path, *said: str):
    fixer = Fixer(fixes_add)
    runner = Covering(fixer, *said)
    case = next(c for c in debug.open_cases(repo) if c["id"] == CASE)
    out = selfdebug.fix(open_core(repo), case, fixer=fixer, runner=runner,
                        judge=Judge(Meaning(True, "same", 0.9)), **ok_stages())
    return out, fixer, runner


@pytest.mark.parametrize("said", [f"failed: {BUSY}, {BROKEN}", f"needed a retry to pass: {BUSY}"])
def test_failures_the_change_does_not_cause_fail_no_round(iaso_repo: Path, said: str) -> None:
    out, fixer, _ = _fix(iaso_repo, said, "passed")
    assert out.state == "fixed" and out.rounds == [] and fixer.models == ["sonnet"], out.detail
    assert "return a + b" in _git(iaso_repo, "show", f"{BRANCH}:src/iaso/calc.py")


def test_a_test_the_change_breaks_still_fails_the_round(iaso_repo: Path) -> None:
    out, fixer, _ = _fix(iaso_repo, f"failed: {BROKEN}, {HARMED}")
    assert out.state == "reported" and len(out.rounds) == 3
    assert fixer.models == ["sonnet", "opus", "fable"]


def test_a_time_limit_is_run_again_without_a_model_then_ends_as_a_report(iaso_repo: Path) -> None:
    out, fixer, runner = _fix(iaso_repo, selfdebug.TIME_LIMIT)
    assert out.state == "reported" and out.rounds == [] and fixer.models == ["sonnet"]
    assert runner.runs == selfdebug.TIME_LIMIT_TRIES
    (row,) = [c for c in debug.open_cases(iaso_repo) if c["id"] == CASE]
    assert "not counted as a round" in row["report"]


def test_a_time_limit_that_clears_on_the_next_run_is_nothing(iaso_repo: Path) -> None:
    out, fixer, _ = _fix(iaso_repo, f"failed: {BUSY}; {selfdebug.TIME_LIMIT}", "passed")
    assert out.state == "fixed" and out.rounds == [] and fixer.models == ["sonnet"], out.detail


def test_log_entries_a_sparse_work_copy_writes_are_staged_and_stay_out_of_the_review(
        iaso_repo: Path) -> None:
    entry = iaso_repo / ".iaso" / "log" / "test-run" / "old.json"
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.write_text("{}", "utf-8")
    _git(iaso_repo, "add", "-f", str(entry))
    _git(iaso_repo, "commit", "-q", "-m", "an entry")
    wt, _branch = selfdebug._worktree(iaso_repo, CASE)
    assert not (wt / ".iaso" / "log" / "test-run" / "old.json").exists()      # sparse
    new = wt / ".iaso" / "log" / "test-run" / "new.json"
    new.parent.mkdir(parents=True, exist_ok=True)
    new.write_text("{}", "utf-8")
    assert ".iaso/log/test-run/new.json" in selfdebug._changed(wt)
    assert "new.json" not in selfdebug._staged(wt)
    assert ".iaso/log/test-run/old.json" not in selfdebug._changed(wt)       # not deleted
    selfdebug._undo(wt)
    assert not new.exists() and _git(wt, "status", "--porcelain").strip() == ""


def test_an_unreachable_api_is_the_environments() -> None:
    assert is_infra("run: API Error: Can't reach the API server (EAI_AGAIN)")
