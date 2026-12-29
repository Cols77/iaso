"""A branch already merged into the CURRENT branch (not into the default branch) raises no
early conflict: its version is in HEAD's history, so there is nothing to choose."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import add_worktree, commit_all, run_git
from awareness.scenario import change, setup
from iaso.api import open_core
from iaso.awareness import publish as pub
from iaso.awareness.turn import claim_changes

pytestmark = pytest.mark.sr("SR-258")


@pytest.mark.parametrize("dry_run", [True, False])
def test_branch_merged_into_current_branch_raises_no_conflict(tmp_path: Path,
                                                              dry_run: bool) -> None:
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group, named by its title.")
    commit_all(other, "feat-x work")
    claim_changes(open_core(other), pub.publish(open_core(other), []))
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    run_git(mine, "merge", "-q", "--no-ff", "-m", "merge feat-x", "feat-x")

    result = change(mine, "A relay pins only the records the owner's words affirm.",
                    dry_run=dry_run)

    assert not any(": ask the owner now, in this turn" in line
                   for line in result.lines), result.lines


@pytest.mark.parametrize("later", ["unrelated commit", "committed version", "uncommitted version"])
def test_only_a_version_head_lacks_still_conflicts(tmp_path: Path, later: str) -> None:
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group, named by its title.")
    commit_all(other, "feat-x work")
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    run_git(mine, "merge", "-q", "--no-ff", "-m", "merge feat-x", "feat-x")
    if later == "unrelated commit":
        (other / "notes.txt").write_text("more\n", encoding="utf-8")
        commit_all(other, "unrelated")
    else:
        change(other, "A relay pins nothing without a title.")
        if later == "committed version":
            commit_all(other, "feat-x again")
    claim_changes(open_core(other), pub.publish(open_core(other), []))

    result = change(mine, "A relay pins only the records the owner's words affirm.",
                    dry_run=True)

    asked = any(": ask the owner now, in this turn" in line for line in result.lines)
    assert asked == (later != "unrelated commit"), result.lines


def test_the_same_text_on_a_branch_never_merged_still_conflicts(tmp_path: Path) -> None:
    main, other = setup(tmp_path)
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    for tree in (other, mine):
        change(tree, "A relay pins the stated group, named by its title.")
        commit_all(tree, f"same words, on {tree.name}")     # else git makes one and the same commit
        claim_changes(open_core(tree), pub.publish(open_core(tree), []))

    result = change(mine, "A relay pins only the records the owner's words affirm.",
                    dry_run=True)

    assert any(": ask the owner now, in this turn" in line for line in result.lines), result.lines
