"""report-f2a57faf (DEC-519): the hand-run report (``iaso merge-check --json``, which is
``merge_report(run_full=False)`` against the default branch) carries the questions of the merge
the quick check holds: a merge in progress on the default branch, and a fast-forward the
post-merge hook just undid. Before, it read ``base..HEAD`` only (empty on the default branch),
so the landing session found no question to ask."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from merge_helpers import commit, git, project, write

from iaso import approvals
from iaso.api import open_core
from iaso.boundary import as_dict, merge_report
from iaso.boundary.premerge import check, run_post_merge

pytestmark = pytest.mark.sr("SR-260")


def _branch_with_question(repo: Path) -> None:
    """main holds confirmed records; feat names SR-002 in a trailer only (no record or linked
    file changes); an ended session left a judge question on SR-002."""
    project(repo)
    approvals.approve(open_core(repo), ["SR-001", "INT-001"])   # SR-002 stays unconfirmed
    commit(repo, "project")
    git(repo, "checkout", "-q", "-b", "feat")
    write(repo, "extra.txt", "work\n")
    commit(repo, "extra\n\nSR: SR-002")
    git(repo, "checkout", "-q", "main")
    core = open_core(repo)
    path = repo / ".iaso" / "session" / "ended" / "judge_questions.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([{
        "key": "other still wanted?", "question": "Is Other still wanted?", "header": "Other",
        "job": "j1", "options": [{"label": "yes", "description": ""}],
        "records": [{"id": "SR-002", "hash": core.index()["SR-002"].hash}]}]),
        encoding="utf-8")


def _asked(repo: Path) -> list[dict]:
    report = merge_report(open_core(repo), "main", run_full=False)
    return list(as_dict(report).get("questions") or [])


def test_the_report_carries_the_questions_of_a_merge_in_progress(repo: Path) -> None:
    _branch_with_question(repo)
    write(repo, "notes.txt", "main side\n")
    commit(repo, "notes")
    git(repo, "merge", "--no-commit", "--no-ff", "--no-verify", "feat")
    assert check(open_core(repo)).questions      # the quick check holds on it
    asked = _asked(repo)
    assert [q["key"] for q in asked] == ["other still wanted?"]
    assert asked[0]["question"] == "Is Other still wanted?" and asked[0]["options"]


def test_the_report_carries_the_questions_of_a_held_fast_forward(repo: Path) -> None:
    _branch_with_question(repo)
    before = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "merge", "-q", "--ff-only", "--no-verify", "feat")
    assert run_post_merge(repo) != 0             # held: the branch is put back
    assert git(repo, "rev-parse", "HEAD").strip() == before
    assert [q["key"] for q in _asked(repo)] == ["other still wanted?"]
    # once that work is in (or the branch moved on), the held merge is no longer reported
    write(repo, "notes.txt", "main side\n")
    commit(repo, "notes")
    assert _asked(repo) == []
