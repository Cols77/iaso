"""A branch already merged into the CURRENT branch (not into the default branch) raises no
early conflict: its version is in HEAD's history, so there is nothing to choose."""

from __future__ import annotations

from pathlib import Path

import pytest

from awareness.gitrepo import add_worktree, commit_all, make_repo, run_git, write_record
from awareness.scenario import change, setup
from iaso.api import open_core
from iaso.awareness import inflight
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


def _asked(root: Path) -> bool:
    result = change(root, "A relay pins only the records the owner's words affirm.", dry_run=True)
    return any(": ask the owner now, in this turn" in line for line in result.lines)


def test_branches_merged_both_ways_that_kept_their_own_words_still_conflict(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other = setup(tmp_path)
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    write_record(mine, "SR-005", "relay checks", feature="FEAT-002",
                 statement="A relay pins nothing without a title.")
    y = commit_all(mine, "feat-y's words")
    change(other, "A relay pins the stated group, named by its title.")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2099-01-01T00:00:00Z")    # git names this base first
    x = commit_all(other, "feat-x's words")
    for tree, theirs in ((mine, x), (other, y)):
        run_git(tree, "merge", "-q", "-s", "ours", "-m", "keep our words", theirs.strip())
    claim_changes(open_core(other), pub.publish(open_core(other), []))

    assert len(run_git(mine, "merge-base", "--all", "feat-x", "feat-y").split()) == 2
    assert _asked(mine)


def test_a_git_failure_is_not_remembered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    main, other = setup(tmp_path)
    change(other, "A relay pins the stated group, named by its title.")
    commit_all(other, "feat-x work")
    claim_changes(open_core(other), pub.publish(open_core(other), []))
    mine = add_worktree(main, tmp_path / "wt-y", "feat-y")
    run_git(mine, "merge", "-q", "--no-ff", "-m", "merge feat-x", "feat-x")
    real = inflight._git
    with monkeypatch.context() as broken:
        broken.setattr(inflight, "_git", lambda root, *args, **kw: (
            (1, b"") if args[0] == "merge-base" else real(root, *args, **kw)))
        assert _asked(mine)
    assert not _asked(mine)


def test_the_oldest_learned_answers_are_forgotten_first(tmp_path: Path,
                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    root = make_repo(tmp_path / "main")
    heads = []
    for n in range(8):
        (root / "n.txt").write_text(str(n), encoding="utf-8")
        commit_all(root, f"commit {n}")
        heads.append(run_git(root, "rev-parse", "HEAD").strip())
    monkeypatch.setattr(pub, "LANDED_MAX", 4)
    for head in heads[:7]:
        assert pub.contains(root, head, heads[-1], allow_git=True)
    assert [pub.contains(root, head, heads[-1]) for head in heads[:7]] == [False] * 3 + [True] * 4


def test_the_inflight_caches_keep_the_order_learned(tmp_path: Path) -> None:
    inflight._write_json(tmp_path / "c.json", {"b": True, "a": True})
    assert list(inflight._read_json(tmp_path / "c.json")) == ["b", "a"]
