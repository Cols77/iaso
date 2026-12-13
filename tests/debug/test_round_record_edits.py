# ruff: noqa: F811
"""SR-509 (INT-155, reworked by DEC-777): a fix round that edits a record under .iaso (intents,
requirements, decisions, features, proofs) beyond the pins its repins move is not failed for it:
the edit is put back, the round goes on with the code alone, and the round names the record and
the rule. Only the round's own changes count, not what the branch already carried. Fixture and
stubs are test_selffix's."""

from __future__ import annotations

from pathlib import Path

import pytest
from debug.test_selffix import (  # noqa: F401 - the fixtures and the scripted fixer
    BRANCH,
    CASE,
    SR1,
    Fixer,
    _fix,
    _git,
    fixes_add,
    fixes_nothing,
    iaso_repo,
    no_real_models,
)

from iaso.selfdebug import RECORD_RULE
from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-509")


def _commits(repo: Path) -> str:
    # a failed round's kept attempt (SR-534) is no fix
    return _git(repo, "rev-list", "--count", "--invert-grep", "--grep=^iaso fixer: round",
                f"main..{BRANCH}").strip()


def _dec(wt: Path) -> Path:
    return next((wt / ".iaso" / "decisions").glob("DEC-001*.md"))


def edits_a_decision(wt: Path) -> None:
    fixes_add(wt)
    path = _dec(wt)
    path.write_text(path.read_text("utf-8") + "rationale: the fixer thought so\n", "utf-8")


def test_ex1_a_record_edit_is_put_back_and_the_code_fix_is_committed(iaso_repo: Path) -> None:
    before = _dec(iaso_repo).read_text("utf-8")
    out, _, _ = _fix(iaso_repo, Fixer(edits_a_decision), Meaning(True, "same", 0.9), rounds=1)
    assert out.state == "fixed", out.detail
    assert "DEC-001" in out.detail and RECORD_RULE in out.detail
    assert _commits(iaso_repo) == "1"
    shown = _git(iaso_repo, "show", f"{BRANCH}:{_dec(iaso_repo).relative_to(iaso_repo).as_posix()}")
    assert shown == before                                   # the edit never reached the branch


def test_ex1_a_record_the_fix_adds_is_taken_out(iaso_repo: Path) -> None:
    def adds_a_decision(wt: Path) -> None:
        fixes_add(wt)
        (_dec(wt).parent / "DEC-002.md").write_text(
            _dec(wt).read_text("utf-8").replace("DEC-001", "DEC-002"), "utf-8")

    out, _, _ = _fix(iaso_repo, Fixer(adds_a_decision), Meaning(True, "same", 0.9), rounds=1)
    assert out.state == "fixed" and "DEC-002" in out.detail, out.detail
    assert "DEC-002" not in _git(iaso_repo, "ls-tree", "-r", "--name-only", BRANCH)


def test_ex4_a_failing_round_names_the_put_back_record_for_the_next_fixer(
        iaso_repo: Path) -> None:
    def edits_and_breaks(wt: Path) -> None:      # the defect stays in calc.py
        fixes_nothing(wt)
        path = _dec(wt)
        path.write_text(path.read_text("utf-8") + "rationale: the fixer thought so\n", "utf-8")

    fixer = Fixer(edits_and_breaks)
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "same", 0.9), rounds=2)
    assert out.state == "waiting"           # SR-514: the second round waits for the pick
    out, _, _ = _fix(iaso_repo, fixer, Meaning(True, "same", 0.9), rounds=2,
                     pick="claude-code:opus")
    assert out.state == "reported" and _commits(iaso_repo) == "0"
    first = out.rounds[0]
    assert "DEC-001" in first and RECORD_RULE in first and "does not pass" in first
    assert "DEC-001" in fixer.previous[0]                   # the second fixer was told


def test_ex2_a_round_whose_only_record_change_is_a_repin_is_not_failed_for_it(
        iaso_repo: Path) -> None:
    out, _, _ = _fix(iaso_repo, Fixer(fixes_add), Meaning(True, "wording only", 0.9))
    assert out.state == "fixed", out.detail
    assert _commits(iaso_repo) == "1"


def test_ex3_record_changes_the_branch_already_carried_do_not_count(
        iaso_repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "carried"
    _git(iaso_repo, "worktree", "add", "-q", "-b", BRANCH, str(other))
    (other / ".iaso" / "requirements" / "SR-001.md").write_text(
        SR1.format(suffix=" exactly"), "utf-8")
    _git(other, "add", "-A")
    _git(other, "commit", "-q", "-m", "records brought from elsewhere")
    out, _, _ = _fix(iaso_repo, Fixer(fixes_add), Meaning(True, "wording only", 0.9))
    assert out.state == "fixed", out.detail
