# ruff: noqa: F811
"""SR-510 (INT-155): ``iaso debug verify <case> --worktree W --test T`` runs the background
fixer's verification (``selfdebug._verify``) on a worktree: the test fails without the source
change and passes with it, the covering tests are green, no new stale link, no record edit
(SR-509), the judge's review logged. Exit 0 when it holds, 1 with the finding when not. The
test runner is stubbed; git is real."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.test_selffix import (  # noqa: F401 - the fixtures and the scripted fixer
    CASE,
    SR1,
    TEST,
    Fixer,
    Judge,
    Runner,
    _git,
    fixes_add,
    iaso_repo,
    no_real_models,
)

from iaso import debug, selfdebug, stale
from iaso.api import open_core
from iaso.understand import judge
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-510")


@pytest.fixture
def work(iaso_repo: Path, monkeypatch):
    """A work copy of the case with the fixer's edit applied by ``edit``, and a runner that
    passes unless calc.py still holds the defect."""
    wt, _ = selfdebug._worktree(iaso_repo, CASE)
    fixer = Fixer(fixes_add)
    fixer.wt = wt
    monkeypatch.setattr(selfdebug, "_runner", lambda wt_core: Runner(fixer))
    return iaso_repo, wt


def _verify(root: Path, wt: Path, test: str = TEST) -> int:
    return debug.run("debug", ["--root", str(root), "verify", CASE,
                               "--worktree", str(wt), "--test", test])


def test_ex1_a_source_change_with_no_test_that_fails_without_it_is_not_resolved(
        work, capsys, monkeypatch) -> None:
    root, wt = work
    fixes_add(wt)
    monkeypatch.setattr(selfdebug, "_runner", lambda wt_core: lambda paths: (True, "passed"))
    assert _verify(root, wt) == 1
    assert "does not fail without the source change" in capsys.readouterr().out


def test_ex2_a_fix_with_a_failing_then_passing_test_verifies_and_logs_the_review(
        work, capsys, monkeypatch) -> None:
    root, wt = work
    fixes_add(wt)
    monkeypatch.setattr(debug, "VERIFY_JUDGE", Judge(Meaning(True, "wording only", 0.9)))
    assert _verify(root, wt) == 0, capsys.readouterr().out
    assert [e.payload["case"] for e in open_core(root).log_read(
        "events", ["selfdebug-review"])] == [CASE]


def test_a_round_that_edits_a_requirement_does_not_verify_naming_it(work, capsys) -> None:
    root, wt = work
    fixes_add(wt)
    (wt / ".iaso" / "requirements" / "SR-001.md").write_text(
        SR1.format(suffix=" of any two numbers"), "utf-8")
    assert _verify(root, wt) == 1
    assert "SR-001" in capsys.readouterr().out


def test_a_decision_edit_is_put_back_and_the_fix_holds(work, capsys, monkeypatch) -> None:
    """SR-509 (DEC-777): the workflow's verify puts the record back and says so."""
    root, wt = work
    fixes_add(wt)
    monkeypatch.setattr(debug, "VERIFY_JUDGE", Judge(Meaning(True, "same", 0.9)))
    path = next((wt / ".iaso" / "decisions").glob("DEC-001*.md"))
    before = path.read_text("utf-8")
    path.write_text(before + "rationale: the fixer thought so\n", "utf-8")
    assert _verify(root, wt) == 0
    assert "DEC-001" in capsys.readouterr().out and path.read_text("utf-8") == before


def test_ex3_a_meaning_change_is_one_owner_question_and_not_resolved(
        work, capsys, monkeypatch) -> None:
    root, wt = work
    fixes_add(wt)
    monkeypatch.setattr(debug, "VERIFY_JUDGE",
                        Judge(Meaning(False, "the sum is now rounded to two decimals")))
    assert _verify(root, wt) == 1
    assert "question" in capsys.readouterr().out
    asked = judge.questions_path(root, stale.current_session(root)).read_text("utf-8")
    assert asked.count('"key"') == 1
    assert [c["state"] for c in debug.all_cases(root) if c["id"] == CASE] in ([], ["open"])
