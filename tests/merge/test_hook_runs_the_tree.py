"""report-cfaa991c: in iaso's own repository the merge hooks run the iaso of the tree being
merged, in no other, and they still run when the Python that installed them is gone."""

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


OWN = "checked by the tree itself"


@pytest.fixture
def own(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """``repo`` as the repository this iaso runs from."""
    monkeypatch.setattr(premerge, "__file__", str(repo / "src/iaso/boundary/premerge.py"))
    return repo


@pytest.mark.parametrize("two_step", [False, True])
def test_a_worktree_s_merge_is_checked_by_its_own_iaso(own: Path, tmp_path: Path,
                                                       two_step: bool) -> None:
    _install(own, sys.executable)
    done = _merge(_tree(own, tmp_path), two_step)
    assert done.returncode != 0
    assert OWN in done.stderr + done.stdout


@pytest.mark.parametrize("two_step", [False, True])
@pytest.mark.parametrize("old", [False, True])
def test_in_another_repository_no_hook_runs_the_project_s_code(
        repo: Path, tmp_path: Path, two_step: bool, old: bool) -> None:
    _install(repo, sys.executable)
    if old:     # the hooks as they were written until 2027-01-02, renewed at a session's start
        for path in (premerge.hook_path(repo), premerge.commit_hook_path(repo)):
            lines = path.read_text(encoding="utf-8").replace(" -P -m ", " -m ").replace(
                premerge._tree_code(), "").split("\n")
            path.write_text("\n".join(lines[:-2]) + "\n" + premerge._TREE_CODE + lines[-2]
                            + "\n", encoding="utf-8")
        tree = _tree(repo, tmp_path)
        assert OWN in _merge(tree, two_step).stderr
        subprocess.run(["git", "merge", "--abort"], cwd=tree, capture_output=True)
        premerge.refresh_hook_code(repo)
    else:
        tree = _tree(repo, tmp_path)
    done = _merge(tree, two_step)
    assert OWN not in done.stderr + done.stdout
    for path in (premerge.hook_path(repo), premerge.commit_hook_path(repo)):
        text = path.read_text(encoding="utf-8")
        assert " -P -m iaso" in text
        premerge.refresh_hook_code(repo)
        assert path.read_text(encoding="utf-8") == text


def _tree(repo: Path, tmp_path: Path) -> Path:
    tree = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(tree))
    for name in ("__init__.py", "boundary/__init__.py", "boundary/premerge.py"):
        write(tree, f"src/iaso/{name}", "")
    write(tree, "src/iaso/__main__.py", f"raise SystemExit({OWN!r})\n")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "--no-verify", "-m", "its own iaso")
    return tree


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
