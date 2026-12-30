"""report-5756a406: a loop whose work is in main must not stay listed as waiting for its landing."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import git

from iaso.understand import loops
from understand.test_intent_loop import _run
from understand.test_loop_open_until_landed import _built
from understand.test_loops import LIVE

pytestmark = pytest.mark.sr("SR-222")


def test_a_loop_closed_uncommitted_whose_work_and_branch_tip_are_in_main_is_not_listed(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    """The branch tip is the head logged at the close and is in main; the work got there too."""
    git(repo, "checkout", "-q", "-B", "main")
    _built(repo, write_record, tmp_path, post=False, commit=False)
    row, = loops.listing(repo, agents=LIVE)["rows"]
    assert "landing" in row["waits"]            # nothing of the work is in main yet
    git(repo, "checkout", "-q", "main")         # the uncommitted work comes along
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "the work, committed outside the loop's branch")
    git(repo, "merge-base", "--is-ancestor", "intent/x", "main")
    assert loops.listing(repo, agents=LIVE)["rows"] == []


def test_a_tip_in_main_without_the_work_is_still_waiting(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    """The tip is in main before anything of the work is, and another commit changes nothing."""
    git(repo, "checkout", "-q", "-B", "main")
    _built(repo, write_record, tmp_path, post=False, commit=False)
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-qm", "something else", "--allow-empty", "--no-verify")
    row, = loops.listing(repo, agents=LIVE)["rows"]
    assert "landing" in row["waits"]


def test_the_owner_closes_a_loop_that_landed_through_another_branch(
        repo: Path, write_record: Any, tmp_path: Path) -> None:
    git(repo, "checkout", "-q", "-B", "main")
    _built(repo, write_record, tmp_path, post=False)
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--squash", "intent/x")
    git(repo, "commit", "-qm", "landed through another branch", "--no-verify")
    row, = loops.listing(repo, agents=LIVE)["rows"]
    assert "landing" in row["waits"]
    drop = ("drop", "--intent", "INT-001", "--landed-with")
    assert _run(repo, *drop, "intent/x") != 0           # not a commit of main
    assert loops.listing(repo, agents=LIVE)["rows"]
    assert _run(repo, *drop, "main") == 0
    assert loops.listing(repo, agents=LIVE)["rows"] == []
