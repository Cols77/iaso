"""INT-161 P1, P3, P4 (SR-532, SR-534, SR-535): one command makes every work copy, a failed
round is committed, one sweep removes unused copies and keeps their work on a branch.

New interface these tests pin: ``iaso.workcopy`` with ``make(root, kind, slug, serves,
free_gb=None) -> Path``, ``ledger(root) -> list[dict]`` (each ``{"path", "serves"}``),
``sweep(root) -> {"removed": [...], "kept": [...]}``, ``Refused``; and
``selfdebug.keep_round(copy, label)``."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import git

SRC = Path(__file__).resolve().parents[2] / "src" / "iaso"


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".gitignore").write_text(".iaso/wt/\n", encoding="utf-8")
    log = repo / ".iaso" / "log" / "test-run"
    log.mkdir(parents=True, exist_ok=True)
    (log / "old.json").write_text("{}\n", encoding="utf-8")
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "-m", "history")
    return repo


def branches(root: Path) -> set[str]:
    return set(git(root, "branch", "--format=%(refname:short)").split())


@pytest.mark.sr("SR-532")
def test_ex1_one_command_makes_a_sparse_copy_and_ledgers_who_it_serves(main: Path) -> None:
    from iaso import workcopy

    path = workcopy.make(main, "debug", "case-1", {"case": "case-1", "pid": os.getpid()})
    assert path == main / ".iaso" / "wt" / "debug-case-1"
    assert (path / "README.md").exists()
    assert not (path / ".iaso" / "log" / "test-run" / "old.json").exists()   # no test-run history
    assert "debug/case-1" in branches(main)
    (entry,) = workcopy.ledger(main)
    assert Path(entry["path"]) == path and entry["serves"]["case"] == "case-1"
    assert (main / ".git" / "iaso-copies").exists()   # the ledger sits in git's shared folder


@pytest.mark.sr("SR-532")
def test_ex2_only_the_one_command_adds_a_worktree() -> None:
    """The fixer, the loop and the fix evaluator all get their tree from workcopy."""
    users = [p for p in SRC.rglob("*.py") if re.search(r"""["']worktree["'],\s*["']add["']""",
                                                       p.read_text("utf-8"))]
    assert [p.name for p in users] == ["workcopy.py"]
    assert "iaso-fixcheck-" not in (SRC / "evaluate" / "proofcheck.py").read_text("utf-8")


@pytest.mark.sr("SR-532")
def test_ex3_a_copy_asked_from_inside_a_copy_is_made_under_mains_wt(main: Path) -> None:
    from iaso import workcopy

    first = workcopy.make(main, "intent", "x", {"loop": "l1", "pid": os.getpid()})
    second = workcopy.make(first, "debug", "y", {"case": "c", "pid": os.getpid()})
    assert second == main / ".iaso" / "wt" / "debug-y"


@pytest.mark.sr("SR-532")
def test_low_disk_is_refused(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import selfdebug, workcopy

    monkeypatch.setattr(selfdebug, "FLOOR_GB", 5)  # conftest zeroes it for the suite

    with pytest.raises(workcopy.Refused):
        workcopy.make(main, "debug", "z", {"case": "z"}, free_gb=1.0)
    assert not (main / ".iaso" / "wt" / "debug-z").exists()


@pytest.mark.sr("SR-534")
def test_ex1_a_failed_round_is_a_commit_and_the_copy_is_clean(main: Path) -> None:
    from iaso import selfdebug, workcopy

    path = workcopy.make(main, "debug", "r1", {"case": "r1", "pid": os.getpid()})
    (path / "README.md").write_text("failed attempt\n", encoding="utf-8")
    (path / "new.py").write_text("x = 1\n", encoding="utf-8")
    before = git(path, "rev-parse", "HEAD")
    selfdebug.keep_round(path, "round 1 failed verify")
    assert git(path, "rev-parse", "HEAD") != before
    assert git(path, "status", "--porcelain", "--untracked-files=all").strip() == ""
    assert "failed attempt" in git(path, "show", "HEAD:README.md")


def _unused(main: Path, name: str, *, detached: bool = False, ledgered: bool = True,
            serves: dict | None = None) -> Path:
    path = main.parent / "sibling-wt" / name
    git(main, "worktree", "add", "-q", *(["--detach", str(path)] if detached
                                         else ["-b", name, str(path)]))
    (path / "work.txt").write_text(f"work of {name}\n", encoding="utf-8")
    if ledgered:     # as if `iaso workcopy` made it
        with (main / ".git" / "iaso-copies").open("a", encoding="utf-8") as out:
            out.write(json.dumps({"path": str(path), "serves": serves or {}}) + "\n")
    return path


@pytest.mark.sr("SR-535")
def test_ex1_an_unused_copy_outside_wt_is_committed_removed_and_its_branch_stays(
        main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "old-a")
    result = workcopy.sweep(main)
    assert not path.exists() and "old-a" in branches(main)
    assert "work of old-a" in git(main, "show", "old-a:work.txt")
    assert path.name in " ".join(map(str, result["removed"]))


@pytest.mark.sr("SR-535")
def test_ex2_a_copy_with_a_live_session_is_untouched(main: Path) -> None:
    from iaso import workcopy

    path = workcopy.make(main, "intent", "live", {"loop": "l", "pid": os.getpid()})
    (path / "wip.txt").write_text("wip\n", encoding="utf-8")
    workcopy.sweep(main)
    assert (path / "wip.txt").exists()
    dead = workcopy.make(main, "intent", "dead", {"loop": "m", "pid": _dead_pid()})
    workcopy.sweep(main)
    assert not dead.exists() and "intent/dead" in branches(main)


@pytest.mark.sr("SR-535")
def test_ex3_a_detached_copy_gets_a_branch_named_after_it(main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "det-b", detached=True)
    workcopy.sweep(main)
    assert not path.exists() and "work of det-b" in git(main, "show", "det-b:work.txt")


@pytest.mark.sr("SR-535")
def test_ex4_a_copy_whose_branch_was_deleted_is_saved_on_a_branch_named_after_it(
        main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "gone-c")
    git(path, "checkout", "-q", "--detach")
    git(main, "branch", "-D", "gone-c")
    workcopy.sweep(main)
    assert not path.exists() and "work of gone-c" in git(main, "show", "gone-c:work.txt")


@pytest.mark.sr("SR-535")
def test_ex5_an_inner_copy_goes_before_the_outer_one(main: Path) -> None:
    from iaso import workcopy

    outer = _unused(main, "outer-d")
    inner = outer / "inner-d"
    git(outer, "worktree", "add", "-q", "-b", "inner-d", str(inner))
    with (main / ".git" / "iaso-copies").open("a", encoding="utf-8") as out:
        out.write(json.dumps({"path": str(inner), "serves": {}}) + "\n")
    (inner / "i.txt").write_text("inner work\n", encoding="utf-8")
    workcopy.sweep(main)
    assert not inner.exists() and not outer.exists()
    assert {"inner-d", "outer-d"} <= branches(main)


@pytest.mark.sr("SR-535")
def test_ignored_work_like_files_keep_the_copy_and_no_branch_is_ever_deleted(
        main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "keep-e")
    (path / ".gitignore").write_text("notes.md\n", encoding="utf-8")
    (path / "notes.md").write_text("thoughts\n", encoding="utf-8")
    git(path, "add", ".gitignore")
    git(path, "commit", "-q", "-m", "ignore")
    before = branches(main)
    result = workcopy.sweep(main)
    assert path.exists() and any("keep-e" in str(k) for k in result["kept"])
    assert before <= branches(main)


@pytest.mark.sr("SR-535")
def test_the_old_removal_paths_are_gone() -> None:
    from iaso.boundary import landing

    for name in ("finished_worktrees", "idle_debug_copies", "remove_idle", "slim_copies"):
        assert not hasattr(landing, name)


@pytest.mark.sr("SR-535")
def test_a_copy_made_by_the_command_for_a_live_pid_is_not_swept(
        main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import workcopy

    monkeypatch.chdir(main)
    assert workcopy.run("workcopy", ["intent", "cmd", "--serves", f"pid={os.getpid()}"]) == 0
    (entry,) = workcopy.ledger(main)
    assert entry["serves"]["pid"] == os.getpid()
    workcopy.sweep(main)
    assert Path(entry["path"]).exists()
    with pytest.raises(SystemExit):
        workcopy.run("workcopy", ["intent", "bad", "--serves", "pid=abc"])


@pytest.mark.sr("SR-535")
def test_a_copy_the_command_did_not_make_is_listed_and_never_touched(main: Path) -> None:
    from iaso import workcopy

    fresh = _unused(main, "hand-f", ledgered=False)
    git(fresh, "add", "-A")
    git(fresh, "commit", "-q", "-m", "w")
    unmerged = _unused(main, "hand-g", ledgered=False)
    empty = main.parent / "sibling-wt" / "hand-h"
    git(main, "worktree", "add", "-q", "-b", "hand-h", str(empty))   # fresh, no commits, clean
    before = git(unmerged, "status", "--porcelain")
    result = workcopy.sweep(main)
    assert fresh.exists() and unmerged.exists() and empty.exists() and result["removed"] == []
    assert len(result["kept"]) == 3 and git(unmerged, "status", "--porcelain") == before
    assert "hand-g" not in git(main, "log", "-1", "--format=%s", "hand-g")


@pytest.mark.sr("SR-535")
def test_the_owners_migration_is_a_dry_run_first_then_saves_and_removes(
        main: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    from iaso import workcopy

    old = _unused(main, "hand-i", ledgered=False)
    monkeypatch.chdir(main)
    assert workcopy.run("workcopy", ["migrate"]) == 0
    assert old.exists() and "would commit 1 changed files" in capsys.readouterr().out
    assert workcopy.run("workcopy", ["migrate", "--apply"]) == 0
    assert not old.exists() and "work of hand-i" in git(main, "show", "hand-i:work.txt")


@pytest.mark.sr("SR-535")
def test_migration_is_owner_only_for_agents() -> None:
    from iaso import guard

    assert any(r.words == ("workcopy", "migrate") for r in guard.TABLE)


@pytest.mark.sr("SR-535")
def test_a_job_keeps_its_copy_until_marked_finished(
        main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso import workcopy

    path = _unused(main, "job-j", serves={"job": "vm-1"})
    workcopy.sweep(main)
    assert path.exists()
    monkeypatch.chdir(main)
    assert workcopy.run("workcopy", ["--done-job", "vm-1"]) == 0
    workcopy.sweep(main)
    assert not path.exists() and "job-j" in branches(main)


@pytest.mark.sr("SR-535")
def test_a_session_keeps_its_copy_until_its_folder_is_marked_ended(main: Path) -> None:
    from iaso import workcopy
    from iaso.paths import state_dir

    folder = state_dir(main) / "session" / "s1"
    folder.mkdir(parents=True)
    path = _unused(main, "sess-k", serves={"session": "s1"})
    workcopy.sweep(main)
    assert path.exists()
    (folder / "ended.json").write_text("{}", encoding="utf-8")
    workcopy.sweep(main)
    assert not path.exists()


@pytest.mark.sr("SR-535")
def test_a_copy_with_a_merge_in_progress_is_kept_and_listed(main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "merge-l")
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "w")
    (main / "other.txt").write_text("x\n", encoding="utf-8")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "main moves")
    git(path, "merge", "-q", "--no-commit", "--no-ff", "main")
    assert (path / git(path, "rev-parse", "--git-path", "MERGE_HEAD").strip()).exists()
    result = workcopy.sweep(main)
    assert path.exists() and "MERGE_HEAD" in " ".join(result["kept"])


@pytest.mark.sr("SR-535")
def test_a_finished_cases_copy_is_removed_once_its_work_is_on_its_branch(main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "case-m", serves={"case": "report-gone", "pid": _dead_pid()})
    workcopy.sweep(main)
    assert not path.exists() and "work of case-m" in git(main, "show", "case-m:work.txt")


@pytest.mark.sr("SR-535")
def test_ex4_a_clean_detached_copy_with_a_commit_on_no_branch_is_saved_on_a_branch(
        main: Path) -> None:
    from iaso import workcopy

    path = _unused(main, "lost-n", detached=True)
    git(path, "add", "-A")
    git(path, "commit", "-q", "-m", "only here")     # clean now, the commit is on no branch
    workcopy.sweep(main)
    assert not path.exists() and "work of lost-n" in git(main, "show", "lost-n:work.txt")
