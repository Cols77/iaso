"""DEC-116 (report-48c5faa0): the owner's words a worktree's sessions logged stay on the machine
that heard them. Before a worktree is removed, its local entries of those kinds and its live
telemetry files are copied into the main checkout's log, untracked."""

from __future__ import annotations

import errno
from pathlib import Path

import pytest
from boundary.test_landing import docs, head
from core.test_log_compaction import put
from mergedriver.mdhelpers import commit_all, run_git

from iaso import log
from iaso.boundary import landing

pytestmark = pytest.mark.sr("SR-321")

KINDS = ("question-answer", "prompt", "premise", "judgment")


def _local(tree: Path) -> dict[str, bytes]:
    """Entries a session in ``tree`` logged: ``kind/file`` -> bytes."""
    put(tree, "question-answer", {"answer": "keep the branch hosts"})
    put(tree, "prompt", {"text": "land it after the fix"})
    put(tree, "premise", {"messages": ["never ask twice"]})
    put(tree, "judgment", {"n": 1})
    log = tree / ".iaso" / "log"
    return {p.relative_to(log).as_posix(): p.read_bytes() for p in log.glob("*/*.json")
            if p.parent.name in KINDS}


def test_a_finished_worktree_s_owner_words_reach_the_main_checkout_before_it_goes(
        repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    docs(tree, "work.md")
    commit_all(tree, "work")
    held = _local(tree)
    assert len(held) == 4
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    removed, _kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == ["wt-feat"] and not tree.exists()
    log = repo / ".iaso" / "log"
    assert {name: (log / name).read_bytes() for name in held if (log / name).is_file()} == held
    tracked = run_git(repo, "ls-files", "--", ".iaso/log").stdout.split()
    staged = run_git(repo, "diff", "--cached", "--name-only").stdout.split()
    assert not any(f".iaso/log/{name}" in tracked + staged for name in held)


def test_a_name_the_main_checkout_holds_is_skipped_when_the_same_and_keeps_the_worktree_if_not(
        repo: Path, tmp_path: Path) -> None:
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    docs(tree, "work.md")
    commit_all(tree, "work")
    held = _local(tree)
    name = next(n for n in held if n.startswith("prompt/"))
    mine = repo / ".iaso" / "log" / name
    mine.parent.mkdir(parents=True, exist_ok=True)
    mine.write_bytes(held[name])
    carried = landing.carry_local_entries(repo, tree)
    assert name not in carried and len(carried) == 3
    mine.write_bytes(b"main's own\n")
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == [] and tree.exists() and "wt-feat" in kept[0] and name in kept[0]
    assert "compare the two copies and move main's aside" in kept[0]
    assert mine.read_bytes() == b"main's own\n"


@pytest.mark.sr("SR-320")
@pytest.mark.parametrize("fault,said", [
    (OSError(errno.ENOSPC, "No space left on device"), "the disk is full: free some space"),
    (PermissionError(errno.EACCES, "Permission denied", "/m/.iaso/log/prompt/x.json"),
     "no permission for /m/.iaso/log/prompt/x.json: correct the permission"),
])
def test_a_failed_copy_keeps_the_worktree_and_names_the_cause_and_the_way_out(
        repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault: OSError,
        said: str) -> None:
    """SR-320 EX-11: nothing is lost; the line names the cause and suggests the resolution."""
    tree = tmp_path / "wt-feat"
    run_git(repo, "worktree", "add", "-q", "-b", "feat", str(tree))
    docs(tree, "work.md")
    commit_all(tree, "work")
    _local(tree)

    carry, faults = log.carry_local_entries, [fault]

    def fails(main: Path, tree: Path) -> list[str]:
        if faults:
            raise faults[0]
        return carry(main, tree)

    monkeypatch.setattr(log, "carry_local_entries", fails)
    before = head(repo)
    run_git(repo, "merge", "-q", "--no-ff", "--no-verify", "-m", "m", "feat")
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == [] and tree.exists()
    assert kept == [f"worktree wt-feat finished but kept: copying its log entries into main "
                    f"failed, {said}; a later landing removes the worktree"]
    faults.clear()                         # the cause resolved: the next landing removes it
    removed, kept = landing.finished_worktrees(repo, before, head(repo))
    assert removed == ["wt-feat"] and not tree.exists()
