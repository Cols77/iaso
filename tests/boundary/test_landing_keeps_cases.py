"""report-8ffde2d0: the landing tidy keeps a worktree that holds a nested worktree or an open
debug case, and a closed case's record survives its worktree in the main checkout."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from boundary.test_landing import docs, head
from mergedriver.mdhelpers import commit_all, run_git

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




