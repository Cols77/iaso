# ruff: noqa: F811
"""SR-653 (INT-184): before a diagnosis or a fixer, a case is tried on today's main and compared
with the older open ones. Agents are scripted, git is real."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from debug.flow import CHECK_TEST, FINDS, GOOD, Flow, commit
from debug.test_selffix import (  # noqa: F401 - fixtures
    CASE,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import caseflow, debug

pytestmark = pytest.mark.sr("SR-653")


def _backdate(repo: Path, when: str) -> None:
    """The commits so far are older than the case; the next ones are newer."""
    subprocess.run(["git", "commit", "-q", "--amend", "--no-edit", "--date", when], cwd=repo,
                   check=True, env={**os.environ, "GIT_COMMITTER_DATE": when})


@pytest.fixture
def filed(iaso_repo: Path) -> Path:
    _backdate(iaso_repo, "2026-01-01T00:00:00Z")
    debug._update(iaso_repo, [CASE], opened=1767312000.0)       # 2026-01-02
    return iaso_repo


def test_ex1_a_case_fixed_on_main_is_closed_with_its_commit_and_nothing_else_runs(
        filed: Path) -> None:
    commit(filed, "a.txt", "a", "before the fix")
    fix = commit(filed, "src/iaso/calc.py", GOOD, "add adds")
    commit(filed, "b.txt", "b", "after the fix")
    flow = Flow(filed, fixes_add, check=FINDS)
    out = flow.run()
    assert out.state == "closed" and fix[:9] in out.detail, out.detail
    assert debug.state(flow.row) == "closed" and fix[:9] in flow.row["closed"]
    assert flow.ran == ["check"]                                # no diagnosis, no fixer


def test_ex1_with_no_commit_to_name_it_is_closed_with_the_check_that_passed(
        iaso_repo: Path) -> None:
    debug.open_case(iaso_repo, id="validate-1", kind="validate", target="SR-999#1",
                    detail="implemented_by target gone.py does not exist")
    flow = Flow(iaso_repo, fixes_add, case="validate-1")
    out = flow.run()
    assert out.state == "closed" and flow.ran == []             # its own step, no agent at all
    assert "passes on today's main" in flow.row["closed"]


def test_a_pass_today_closes_nothing_when_it_never_failed(filed: Path) -> None:
    """A test that passed when the case was filed too shows nothing: the case goes on."""
    commit(filed, "a.txt", "a", "later")
    flow = Flow(filed, fixes_add, check=FINDS)
    flow.runner = lambda paths: (True, "passed")
    out = flow.run()
    assert out.state != "closed" and "diagnosis" in flow.ran
    assert "nothing shows it failed when filed" in flow.row["check"]["why"]


def test_ex2_a_case_that_is_an_older_one_again_follows_it_and_ends_with_it(
        iaso_repo: Path) -> None:
    debug.open_case(iaso_repo, id="hook-newer", kind="hook-error", target="prompt",
                    detail="TypeError: the total is off")
    flow = Flow(iaso_repo, fixes_add, case="hook-newer",
                check={"test": "", "why": "same cause", "same_as": CASE})
    out = flow.run()
    assert out.state == "aside" and flow.ran == ["check"]
    assert CASE in flow.check.seen[0]                           # it was shown the older ones
    assert flow.run().state == "aside" and flow.ran == ["check"]        # never fixed twice
    older = Flow(iaso_repo, fixes_add)
    assert older.run().state == "fixed"
    assert debug.state(flow.row) == "waiting"                   # not before the fix is confirmed
    debug.finish(iaso_repo, CASE, proven="2026-12-24")
    assert debug.state(older.row) == "confirmed" and debug.state(flow.row) == "closed"


def test_an_agent_naming_a_case_that_is_not_an_older_open_one_is_not_followed(
        iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add, check={"test": "", "why": "x", "same_as": "made-up"})
    assert flow.run().state == "fixed" and not flow.row.get("duplicate_of")


def test_ex3_a_report_in_words_goes_on_to_the_diagnosis_and_says_so(iaso_repo: Path) -> None:
    flow = Flow(iaso_repo, fixes_add)
    out = flow.run()
    assert out.state == "fixed" and flow.ran[:2] == ["check", "diagnosis"]
    assert flow.row["check"] == {"happens": "cannot", "why": "a report in words only"}
    assert flow.diagnoser.kws[0]["check"]["happens"] == "cannot"


def test_ex4_a_commit_that_only_names_the_case_closes_nothing(filed: Path) -> None:
    commit(filed, "a.txt", "a", f"work on {CASE}")
    flow = Flow(filed, fixes_add, check=FINDS)
    out = flow.run()
    assert out.state == "fixed" and flow.row["check"]["happens"] == "yes"
    assert flow.ran == ["check", "diagnosis", "fix", "review"]


def test_the_failing_test_of_the_check_is_kept_and_handed_to_the_fixer(filed: Path) -> None:
    flow = Flow(filed, fixes_add, check=FINDS)
    assert flow.run().state == "fixed"
    assert flow.row["retry"]["test"] == CHECK_TEST and "test_adds" in flow.row["retry"]["text"]
    assert CHECK_TEST in flow.fixer.seen[0]
    assert "test_adds" in _git(filed, "show", "debug/hook-stop-1:tests/test_check.py")


def test_the_checks_other_writes_are_not_kept_and_main_is_untouched(filed: Path) -> None:
    flow = Flow(filed, fixes_add, check=FINDS)

    def writes_more(wt: Path) -> None:
        (wt / "src" / "iaso" / "calc.py").write_text(GOOD, "utf-8")
        (wt / "tests").mkdir(exist_ok=True)
        (wt / "tests" / "test_check.py").write_text("def test_adds():\n    pass\n", "utf-8")

    flow.check.effect = writes_more
    head = _git(filed, "rev-parse", "HEAD")
    flow.run()
    assert flow.row["check"]["happens"] == "yes"        # its own edit did not hide the defect
    assert _git(filed, "rev-parse", "HEAD") == head
    assert _git(filed, "status", "--porcelain", "--untracked-files=no") == ""


@pytest.mark.parametrize("name", ["/etc/test_x.py::t", "tests/../../test_x.py::t",
                                  "src/iaso/test_x.py::t", "tests/helper.py::t", ""])
def test_only_a_test_file_of_the_copy_is_taken(tmp_path: Path, name: str) -> None:
    assert caseflow.test_of(tmp_path, name) is None
