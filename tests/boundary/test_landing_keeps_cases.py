"""report-8ffde2d0: the landing tidy keeps a worktree that holds a nested worktree or an open
debug case, and a closed case's record survives its worktree in the main checkout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from boundary.test_landing import docs, head
from mergedriver.mdhelpers import commit_all, run_git

from iaso import debug, selfdebug
from iaso.boundary import landing

pytestmark = pytest.mark.sr("SR-320")


def _finished(repo: Path, tree: Path) -> str:
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    (tree / ".gitignore").write_text(".iaso/wt/\n.iaso/cache/\n", encoding="utf-8")
    docs(tree, "work.md")
    commit_all(tree, "work")
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    return before


def _case(tree: Path, state: str) -> Path:
    path = tree / ".iaso" / "cache" / "debug" / "report-x.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"id": "report-x", "kind": "report", "target": "flagged",
                                "detail": "d", "state": state}), encoding="utf-8")
    return path


def test_a_worktree_holding_a_nested_worktree_or_an_open_case_is_kept(
        repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt-feat"
    before = _finished(repo, tree)
    nested = tree / ".iaso" / "wt" / "debug-report-x"
    run_git(tree, "worktree", "add", "-q", "-b", "debug/report-x", str(nested))
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == [] and nested.is_dir()
    assert len(kept) == 1 and "debug-report-x" in kept[0]
    assert "move it out" in kept[0] and "a later landing removes" in kept[0]   # what resolves it
    assert not selfdebug._carried(repo, tree)
    run_git(repo, "worktree", "remove", "--force", str(nested))
    case = _case(tree, "open")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == [] and case.is_file()
    assert len(kept) == 1 and "report-x" in kept[0]
    assert "let their fixer finish" in kept[0] and "copies their records into main" in kept[0]
    case.write_text(case.read_text("utf-8").replace('"open"', '"resolved"'), encoding="utf-8")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))   # resolved: removed
    assert removed == ["wt-feat"] and kept == []


def test_a_closed_case_record_reaches_the_main_checkout_before_its_worktree_goes(
        repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt-feat"
    before = _finished(repo, tree)
    _case(tree, "resolved")
    removed, _kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == ["wt-feat"]
    assert [c["id"] for c in debug.all_cases(repo)] == ["report-x"]
