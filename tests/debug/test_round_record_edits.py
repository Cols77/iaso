# ruff: noqa: F811
"""SR-509 (INT-155): a fix round fails when its own diff changes a record under .iaso (intents,
requirements, decisions, features, proofs) beyond the pins its repins move; the round names the
record and nothing is committed. Only the round's own changes count, not what the branch
already carried. Fixture and stubs are test_selffix's."""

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
    iaso_repo,
    no_real_models,
)

from iaso.understand.repin import Meaning

pytestmark = pytest.mark.sr("SR-509")


def _commits(repo: Path) -> str:
    return _git(repo, "rev-list", "--count", f"main..{BRANCH}").strip()


def test_ex1_a_round_that_rewords_a_requirement_fails_naming_it_and_commits_nothing(
        iaso_repo: Path) -> None:
    def rewords(wt: Path) -> None:
        fixes_add(wt)
        (wt / ".iaso" / "requirements" / "SR-001.md").write_text(
            SR1.format(suffix=" of any two numbers"), "utf-8")

    # the judge reads the new words as the same meaning: only the record edit fails the round
    out, _, _ = _fix(iaso_repo, Fixer(rewords), Meaning(True, "wording only", 0.9), rounds=1)
    assert out.state == "reported", out.detail
    assert "SR-001" in out.detail
    assert _commits(iaso_repo) == "0"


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
