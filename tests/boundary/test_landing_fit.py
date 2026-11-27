"""SR-296 EX-7 (a held merge finished by hand starts the landing), SR-320 EX-9 (a loop living in
the worktree keeps it), SR-329 (the tidy commit takes the shared log entries the landing wrote)."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import pytest
from boundary.test_landing import docs, head, land_branch
from core.test_log_compaction import put
from mergedriver.mdhelpers import commit_all, run_git

from iaso.boundary import landing
from iaso.boundary.premerge import install_land_hook, unstaged_iaso


@pytest.mark.sr("SR-296")
def test_ex7_a_held_merge_finished_with_git_commit_starts_the_landing(
        repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IASO_FAKE_DISPATCH", "1")
    monkeypatch.setenv("PYTHONPATH", str(Path(__file__).parents[2] / "src"))
    install_land_hook(repo, sys.executable)
    run_git(repo, "checkout", "-q", "-b", "feat")
    docs(repo, "x.txt")
    commit_all(repo, "feat")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "--no-commit", "feat")
    run_git(repo, "commit", "-q", "-m", "m")
    sha = head(repo)
    for _ in range(300):  # the landing job runs detached
        if landing.marker(repo, sha).exists():
            break
        time.sleep(0.1)
    assert landing.marker(repo, sha).exists()


def _tree_with_loop(repo: Path, tmp_path: Path) -> Path:
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    docs(tree, "work.md")
    commit_all(tree, "work")
    path = tree / ".iaso" / "session" / "s9" / "intent" / "abc.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"intent": "INT-001", "stages": {"clarify": {"state": "open"}}}),
                    "utf-8")  # an adopted loop: it names no path and no branch
    return tree


@pytest.mark.sr("SR-320")
def test_ex9_an_open_loop_in_the_worktrees_own_session_keeps_it(repo: Path,
                                                                 tmp_path: Path) -> None:
    tree = _tree_with_loop(repo, tmp_path)
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert tree.exists() and removed == []
    assert kept == ["worktree wt-feat finished but kept: an open intent loop lives there"]


def _entries(repo: Path) -> set[str]:
    out = run_git(repo, "status", "--porcelain", "--untracked-files=all", "--", ".iaso/log")
    return {line[3:] for line in out.stdout.splitlines()}


def _own(repo: Path, kind: str, payload: dict) -> str:
    """An entry the landing job's own process writes (``put`` stands for another session)."""
    from iaso.api import open_core

    return ".iaso/log/" + open_core(repo).log_append("events", kind, payload).name


@pytest.mark.sr("SR-329")
def test_ex1_ex2_the_tidy_commit_takes_only_the_landing_s_own_shared_entries(
        repo: Path) -> None:
    sha, before = land_branch(repo, lambda root: docs(root, "x.txt"))
    for n, kind in enumerate(["waiver", "approval", "prompt"] * 3):
        put(repo, kind, {"n": n})             # written by other sessions
    put(repo, "verdict", {"n": 1})
    own = _own(repo, "waiver", {"n": "landing"})
    landing.land(repo, sha, before)
    shown = run_git(repo, "show", "--name-only", "--format=", "HEAD").stdout.split()
    assert own in shown
    assert [p for p in shown if p.startswith(".iaso/log/") and "/archive" not in p] == [own]
    left = _entries(repo)                     # other sessions' entries wait for their commit
    assert sum("/waiver/" in p for p in left) == 3 and sum("/approval/" in p for p in left) == 3
    assert not any("/verdict/" in p for p in shown)
    assert list((repo / ".iaso" / "log" / "verdict").glob("*.json"))


@pytest.mark.sr("SR-329")
def test_ex3_main_s_own_uncommitted_shared_entries_do_not_hold_a_merge(repo: Path) -> None:
    put(repo, "waiver", {"n": 1})
    assert unstaged_iaso(repo) == []
    (repo / ".iaso" / "requirements").mkdir(exist_ok=True)
    (repo / ".iaso" / "requirements" / "SR-900.md").write_text("x\n", encoding="utf-8")
    assert unstaged_iaso(repo) == [".iaso/requirements/SR-900.md"]


@pytest.mark.sr("SR-329")
def test_ex4_another_session_s_entry_is_not_taken_by_a_later_landing(repo: Path) -> None:
    sha, before = land_branch(repo, lambda root: docs(root, "x.txt"))
    landing.land(repo, sha, before)
    run_git(repo, "checkout", "-q", "-b", "feat2")
    docs(repo, "y.txt")
    commit_all(repo, "feat2")
    run_git(repo, "checkout", "-q", "main")
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m2", "feat2")
    put(repo, "waiver", {"n": 1})             # another session, after the first tidy commit
    landing.land(repo, head(repo), sha)
    assert len([p for p in _entries(repo) if "/waiver/" in p]) == 1


@pytest.mark.sr("SR-320")
def test_a_finished_worktree_holding_ignored_work_is_kept(repo: Path, tmp_path: Path) -> None:
    # iaso-ple, 2026-11-27: a worktree whose only work was an ignored runs/ folder (the only copy
    # of trial evidence) was removed with it; caches and iaso's own folder are not work
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    (tree / ".gitignore").write_text("runs/\n__pycache__/\n", encoding="utf-8")
    docs(tree, "work.md")
    commit_all(tree, "work")
    (tree / "runs").mkdir()
    (tree / "runs" / "trial-4.json").write_text("{}", encoding="utf-8")
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "x.pyc").write_bytes(b"")
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert tree.exists() and removed == []
    assert kept == ["worktree wt-feat finished but kept: ignored files that may be work (runs/)"]
    shutil.rmtree(tree / "runs")                     # once it is gone, the worktree goes
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == ["wt-feat"] and not tree.exists()
