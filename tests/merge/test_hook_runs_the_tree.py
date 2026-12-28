"""report-cfaa991c: the merge hooks run the iaso of the tree being merged when that tree holds
iaso's own source, and still run when the Python that installed them is gone."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from merge_helpers import commit, git, write

from iaso.boundary import premerge

pytestmark = pytest.mark.sr("SR-260")


def _merge(tree: Path, two_step: bool, **env: str) -> subprocess.CompletedProcess[str]:
    """Merge feat, by one ``git merge`` (pre-merge-commit) or finished by ``git commit``
    (prepare-commit-msg)."""
    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=tree, capture_output=True, text=True,
                              env={**os.environ, **env})

    if not two_step:
        return run("merge", "--no-ff", "-m", "m", "feat")
    assert run("merge", "--no-ff", "--no-commit", "feat").returncode == 0
    return run("commit", "-m", "m")


def _install(repo: Path, interpreter: str) -> None:
    premerge.install_hook(repo, interpreter)
    premerge.install_commit_hook(repo, interpreter)
    git(repo, "checkout", "-q", "-b", "feat")
    write(repo, "notes.md", "n\n")
    commit(repo, "notes")
    git(repo, "checkout", "-q", "main")


@pytest.mark.parametrize("two_step", [False, True])
def test_a_worktree_s_merge_is_checked_by_its_own_iaso(repo: Path, tmp_path: Path,
                                                       two_step: bool) -> None:
    _install(repo, sys.executable)
    tree = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    for name in ("__init__.py", "boundary/__init__.py", "boundary/premerge.py"):
        write(tree, f"src/iaso/{name}", "")
    write(tree, "src/iaso/__main__.py", "raise SystemExit('checked by the tree itself')\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "--no-verify", "-m", "its own iaso")
    done = _merge(tree, two_step)
    assert done.returncode != 0
    assert "checked by the tree itself" in done.stderr + done.stdout


@pytest.mark.parametrize("two_step", [False, True])
def test_the_hook_runs_the_iaso_on_path_when_its_python_is_gone(repo: Path, tmp_path: Path,
                                                                two_step: bool) -> None:
    _install(repo, str(tmp_path / "gone" / "python"))
    other = tmp_path / "bin" / "iaso"
    other.parent.mkdir()
    other.write_text('#!/bin/sh\necho "found: $*"\nexit 1\n', encoding="utf-8")
    other.chmod(0o755)
    done = _merge(repo, two_step, PATH=f"{other.parent}{os.pathsep}{os.environ['PATH']}")
    assert done.returncode != 0
    assert "found: merge-check --hook " in done.stderr + done.stdout
