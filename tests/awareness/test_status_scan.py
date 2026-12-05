"""report-6b5d0287: ``iaso status`` says "also being changed elsewhere: nothing" only when
it read every other worktree and branch and they hold nothing. A worktree nobody ran a
session in (commits made by hand, so no published list) and work linked to no record (new
tests) used to be invisible."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import commit_all, requirement, run_git
from awareness.scenario import setup
from iaso.api import open_core
from iaso.awareness.lines import status_data, status_section
from iaso.present import owner_text


def _cli_tests(root: Path) -> None:
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_cli.py").write_text("def test_cli():\n    pass\n", encoding="utf-8")


def test_nothing_is_said_when_every_other_place_holds_nothing(tmp_path: Path) -> None:
    main, _other = setup(tmp_path)
    assert status_section(open_core(main))[0] == owner_text.STATUS_NO_OVERLAPS


def test_status_reads_a_hand_committed_worktree_branch(tmp_path: Path) -> None:
    """Issue 006: the CLI tests sit on a worktree branch, committed by hand."""
    main, other = setup(tmp_path)
    _cli_tests(other)
    requirement(other, "SR-005", "relay checks", "A relay pins the stated group.")
    commit_all(other, "cli tests and the relay group, by hand")
    lines = status_section(open_core(main))
    assert owner_text.STATUS_NO_OVERLAPS not in lines
    assert lines[0] == owner_text.STATUS_OVERLAPS_HEADER
    assert any("SR-005" in line and "feat-x" in line and "(worktree " in line
               for line in lines), lines
    assert any("feat-x" in line and "tests/test_cli.py" in line
               and "linked to no record" in line for line in lines), lines
    data = status_data(open_core(main))
    assert ("SR-005", "feat-x") in {(o["record"], o["branch"]) for o in data["overlaps"]}
    assert data["unlinked"][0]["paths"] == ["tests/test_cli.py"]


def test_status_reads_a_branch_without_a_worktree_at_once(tmp_path: Path) -> None:
    """No session start has scanned the branch yet: status scans it itself."""
    main, _other = setup(tmp_path)
    run_git(main, "checkout", "-q", "-b", "feat-z")
    _cli_tests(main)
    commit_all(main, "cli tests")
    run_git(main, "checkout", "-q", "main")
    lines = status_section(open_core(main))
    assert any("feat-z" in line and "tests/test_cli.py" in line for line in lines), lines


def test_a_merged_branch_is_not_named(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    run_git(main, "merge", "-q", "--no-verify", "--no-edit", "feat-x")
    assert not any("feat-x" in line for line in status_section(open_core(main)))


def test_a_branch_that_could_not_be_read_is_named_not_skipped(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other = setup(tmp_path)
    _cli_tests(other)
    commit_all(other, "cli tests")
    monkeypatch.setattr("iaso.awareness.scan._diff", lambda *args: None)
    lines = status_section(open_core(main))
    assert owner_text.STATUS_NO_OVERLAPS not in lines
    assert any("feat-x" in line and "not read" in line for line in lines), lines
