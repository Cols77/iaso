# ruff: noqa: F811
"""SR-389: only a failure the change causes fails a self-fix round and retries it one level up. A
covering test that passes on its own, or fails without the change too, and a covering run that
ends at the time limit, are the environment's; the sparse work copy's own log entries break
nothing. Fixer, runner and judge are scripted, git is real, no model is called."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from debug.staged import FIRST, ok_stages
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

from iaso import debug, links, selfdebug
from iaso.api import open_core
from iaso.contracts import is_infra
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-389")

BUSY = "tests/test_busy.py::test_budget"          # fails only beside the others
BROKEN = "tests/test_old.py::test_was_broken"     # fails with and without the change
HARMED = "tests/test_other.py::test_harmed"       # fails only with the change
HELPED = "tests/test_uses.py::test_helped"        # fails when the helper it uses is harmed
PARAM = "tests/test_p.py::test_p[a, b.py]"        # an id holding a comma and a file name


def _failed(*ids: str, flaky: bool = False, late: bool = False) -> links.Said:
    head = "needed a retry to pass: " if flaky else "failed: "
    return links.Said(head + ", ".join(ids), failed=ids, late=late)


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
        helper = self.fixer.wt / "tests" / "helper.py"
        known = {TEST: fixed, BUSY: True, BROKEN: False, HARMED: not fixed, PARAM: not fixed,
                 HELPED: not helper.exists() or "harm" not in helper.read_text("utf-8")}
        if paths[0] not in known:     # as pytest on an id it cannot find
            return False, links.Said("ERROR: not found", other=True)
        ok = known[paths[0]]
        return ok, "passed" if ok else "failed"


def _fix(repo: Path, *said: str, step=fixes_add):
    fixer = Fixer(step)
    runner = Covering(fixer, *said)
    case = next(c for c in debug.open_cases(repo) if c["id"] == CASE)
    out = selfdebug.fix(open_core(repo), case, fixer=fixer, runner=runner,
                        judge=Judge(Meaning(True, "same", 0.9)), pick=FIRST, **ok_stages())
    return out, fixer, runner


@pytest.mark.parametrize("said", [_failed(BUSY, BROKEN), _failed(BUSY, flaky=True)])
def test_failures_the_change_does_not_cause_fail_no_round(iaso_repo: Path, said: str) -> None:
    out, fixer, _ = _fix(iaso_repo, said, "passed")
    assert out.state == "fixed" and out.rounds == [] and fixer.models == ["sonnet"], out.detail
    assert "return a + b" in _git(iaso_repo, "show", f"{BRANCH}:src/iaso/calc.py")


def test_a_test_the_change_breaks_still_fails_the_round(iaso_repo: Path) -> None:
    out, fixer, _ = _fix(iaso_repo, _failed(BROKEN, HARMED))
    assert out.state == "waiting" and len(out.rounds) == 1   # SR-514: the next round waits
    assert fixer.models == ["sonnet"]


def test_a_time_limit_is_run_again_without_a_model_then_ends_as_a_report(iaso_repo: Path) -> None:
    out, fixer, runner = _fix(iaso_repo, links.Said(selfdebug.TIME_LIMIT, late=True))
    assert out.state == "reported" and out.rounds == [] and fixer.models == ["sonnet"]
    assert runner.runs == selfdebug.TIME_LIMIT_TRIES
    (row,) = [c for c in debug.open_cases(iaso_repo) if c["id"] == CASE]
    assert "not counted as a round" in row["report"]


def test_a_time_limit_that_clears_on_the_next_run_is_nothing(iaso_repo: Path) -> None:
    out, fixer, _ = _fix(iaso_repo, _failed(BUSY, late=True), "passed")
    assert out.state == "fixed" and out.rounds == [] and fixer.models == ["sonnet"], out.detail


def test_a_failure_caused_by_a_changed_helper_outside_src_counts(iaso_repo: Path) -> None:
    (iaso_repo / "tests").mkdir(exist_ok=True)
    (iaso_repo / "tests" / "helper.py").write_text("fine\n", "utf-8")
    _git(iaso_repo, "add", "tests/helper.py")
    _git(iaso_repo, "commit", "-q", "-m", "a helper")

    def harms_the_helper(wt: Path) -> None:
        fixes_add(wt)
        (wt / "tests" / "helper.py").write_text("harm\n", "utf-8")

    out, _, _ = _fix(iaso_repo, _failed(HELPED), step=harms_the_helper)
    assert out.state == "waiting" and len(out.rounds) == 1, out.detail


@pytest.mark.parametrize("said", [
    _failed(PARAM),
    _failed("tests/test_gone.py::test_gone"),     # a rerun that finds no such test
    links.Said(f"AssertionError: '{selfdebug.TIME_LIMIT}'"),   # test output, not a time limit
])
def test_a_real_failure_is_neither_dismissed_nor_taken_for_a_time_limit(
        iaso_repo: Path, said: str) -> None:
    out, _, _ = _fix(iaso_repo, said)
    assert out.state == "waiting" and len(out.rounds) == 1, out.detail


def test_the_covering_run_hands_over_whole_ids(monkeypatch) -> None:
    report = SimpleNamespace(run_id="r", ok=False, flaky=(), failed=(PARAM, BUSY), timed_out=False,
                             aborted=None, discarded=None, collection_errors=(), selection=None,
                             reused=None)
    monkeypatch.setattr("iaso.verify.open_verify",
                        lambda core: SimpleNamespace(run=lambda **kw: report))
    monkeypatch.setattr(links, "test_budget_s", lambda core, budget_s: 1.0)
    ok, said = links.default_runner(None)(["src/iaso/a.py"])
    assert not ok and said.failed == (PARAM, BUSY) and not said.late and not said.other


def test_a_direct_rerun_says_when_it_found_nothing_or_ran_too_long(
        repo: Path, monkeypatch) -> None:
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_s.py").write_text(
        "import time\n\n\ndef test_fails():\n    assert False\n\n\n"
        "def test_slow():\n    time.sleep(60)\n", "utf-8")
    run = selfdebug._runner(SimpleNamespace(root=repo))
    assert not run(["tests/test_s.py::test_fails"])[1].other
    assert run(["tests/test_s.py::test_missing"])[1].other
    monkeypatch.setattr(selfdebug, "RERUN_TIMEOUT_S", 0.5)
    assert run(["tests/test_s.py::test_slow"])[1].late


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
