"""SR-539: an approval in the owner's name from before this machine kept proof, and without any,
counts for nothing and holds no push; a forgery dated back gets nowhere, and no colleague's real
approval is taken away. Through iaso's own git hooks, a real remote and other clones."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from awareness.gitrepo import requirement, write_record
from conftest import git

from iaso import log, ownerstore, validate
from iaso.api import open_core
from iaso.approvals import approval_items
from iaso.boundary import landing, premerge, prepush
from iaso.paths import IasoPaths

pytestmark = pytest.mark.sr("SR-539")

LONG_AGO = 1_000_000_000


@pytest.fixture
def world(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    """A project with one requirement, pushed; proof is kept from now on; iaso's hooks run."""
    monkeypatch.setattr(log, "OWNER_HOOK", False)
    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    requirement(repo, "SR-001", "greets", "The tool greets.")
    _save(repo, "record")
    bare = tmp_path / "far.git"
    git(repo, "clone", "-q", "--bare", str(repo), str(bare))
    git(repo, "remote", "add", "origin", str(bare))
    git(repo, "fetch", "-q", "origin")
    ownerstore.record(repo, {"note": "first proof"})
    premerge.install_pre_commit_hook(repo, sys.executable)
    prepush.install_pre_push_hook(repo, sys.executable)
    return repo, bare


def _save(root: Path, message: str) -> None:
    git(root, "add", "-A", "-f")
    git(root, "commit", "-q", "--no-verify", "-m", message)


def _approve(root: Path, at: float, proof: bool = False) -> None:
    entry: dict[str, Any] = {
        "v": 1, "kind": "approval", "marker": "none", "prev": None,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at)),
        "payload": {"by": "owner", "records": approval_items(open_core(root), ["SR-001"])}}
    entry["digest"] = log.entry_digest(entry)
    folder = IasoPaths(root).log_kind_dir("approval")
    folder.mkdir(parents=True, exist_ok=True)
    name = time.strftime("%Y%m%dT%H%M%S", time.gmtime(at)) + ".000001Z-abababab.json"
    (folder / name).write_bytes(log.canonical_json(entry) + b"\n")
    if proof:
        ownerstore.record(root, entry)


def _state(root: Path) -> str:
    return open_core(root).status(["SR-001"])["SR-001"].confirmation


def _clone(bare: Path, to: Path, *args: str) -> Path:
    git(bare, "clone", "-q", *args, str(bare), str(to))
    git(to, "config", "user.email", "x@example.com")
    git(to, "config", "user.name", "X")
    return to


def _push(root: Path, *refs: str) -> tuple[int, str]:
    done = subprocess.run(["git", "push", "origin", *refs], cwd=root, capture_output=True,
                          text=True, check=False)
    return done.returncode, done.stdout + done.stderr


def _errors(root: Path) -> list[Any]:
    return [f for f in validate.validate(open_core(root))
            if f.severity == "error" and f.code == "approval"]


def test_an_old_approval_of_main_holds_no_push_and_counts_nowhere(
        world: tuple[Path, Path], tmp_path: Path) -> None:
    """A landing archives it, as here."""
    repo, bare = world
    _approve(repo, LONG_AGO)
    _save(repo, "saved before iaso kept proof")
    moved = ownerstore.archive_old(open_core(repo))
    landing._commit(repo, [], moved, "0" * 40)
    code, said = _push(repo, "main")
    assert code == 0, said
    git(repo, "fetch", "-q")
    assert _state(repo) == "proposed" and _errors(repo) == []
    other = _clone(bare, tmp_path / "other")
    assert _state(other) == "proposed" and _errors(other) == []
    # put back where it was, by a branch: held as any new one
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "revert", "--no-edit", "HEAD")
    git(repo, "checkout", "-q", "main")
    code, said = _push(repo, "side:main")
    assert code == 1 and "abababab" in said


@pytest.mark.parametrize("remote", ["main landed", "a branch with it pushed", "still empty"])
def test_with_no_landing_since_the_push_is_only_to_be_repeated(
        world: tuple[Path, Path], tmp_path: Path, remote: str) -> None:
    repo, bare = world
    _approve(repo, LONG_AGO)
    _save(repo, "saved before iaso kept proof")
    if remote == "a branch with it pushed":
        git(repo, "push", "-q", "--no-verify", "origin", "main:shared")
        git(repo, "fetch", "-q")
    elif remote == "still empty":
        bare.rename(tmp_path / "gone")      # git's files are read-only: Windows removes none
        git(repo, "init", "-q", "--bare", "-b", "main", str(bare))
        git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    code, said = _push(repo, "main")
    assert code == 1 and "push again" in said
    code, said = _push(repo, "main")
    assert code == 0, said
    assert _state(_clone(bare, tmp_path / "other")) == "proposed"


@pytest.mark.parametrize("how", ["not checked out", "log left out", "checked out"])
def test_a_forgery_dated_back_on_a_branch_is_held(world: tuple[Path, Path], how: str) -> None:
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    _approve(repo, LONG_AGO)
    git(repo, "add", "-A", "-f")
    assert subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=repo, capture_output=True,
                          check=False).returncode == 1
    _save(repo, "past the commit check")
    if how == "not checked out":
        git(repo, "checkout", "-q", "main")
    elif how == "log left out":
        git(repo, "sparse-checkout", "set", "--no-cone", "/*", "!/.iaso/log/")
    for _again in range(2):
        code, said = _push(repo, "side:main")
        assert code == 1 and "abababab" in said


def test_a_colleagues_real_approval_is_held_until_they_land_it_never_archived(
        world: tuple[Path, Path], tmp_path: Path) -> None:
    theirs, bare = world
    mine = _clone(bare, tmp_path / "mine")
    git(theirs, "checkout", "-q", "-b", "feat")
    _approve(theirs, time.time() - 3600, proof=True)
    _save(theirs, "their approval")
    git(theirs, "push", "-q", "--no-verify", "origin", "feat")
    ownerstore.record(mine, {"note": "proof kept here from today only"})
    git(mine, "fetch", "-q")
    [held] = premerge.owner_holds(mine, "origin/main", "origin/feat")
    assert "another developer's counts once it is on the default branch" in held
    git(theirs, "push", "-q", "--no-verify", "origin", "feat:main")
    git(mine, "pull", "-q", "--no-verify", "origin", "main")
    assert not ownerstore.archive_old(open_core(mine)) and _state(mine) == "confirmed"


@pytest.mark.parametrize("take_in", ["cherry-pick", "reset -q --hard"])
def test_a_colleagues_real_approval_taken_in_by_hand_is_left_alone(
        world: tuple[Path, Path], tmp_path: Path, take_in: str) -> None:
    """Neither meets a merge check. Their commit brought it, so it is not taken for an old one
    of this machine's, even with their branch gone; it counts once they push it."""
    theirs, bare = world
    mine = _clone(bare, tmp_path / "mine")
    git(theirs, "checkout", "-q", "-b", "feat")
    _approve(theirs, time.time() - 3600, proof=True)
    _save(theirs, "their approval")
    git(theirs, "push", "-q", "--no-verify", "origin", "feat")
    ownerstore.record(mine, {"note": "proof kept here from today only"})
    prepush.install_pre_push_hook(mine, sys.executable)
    git(mine, "fetch", "-q")
    git(mine, *take_in.split(), "origin/feat")
    git(mine, "update-ref", "-d", "refs/remotes/origin/feat")
    for _again in range(2):
        code, said = _push(mine, "main")
        assert code == 1 and "push again" not in said
    git(theirs, "push", "-q", "--no-verify", "origin", "feat:main")
    assert _state(_clone(bare, tmp_path / "other")) == "confirmed"


def test_a_clone_that_never_fetched_the_default_branch_archives_nothing(
        world: tuple[Path, Path]) -> None:
    repo, _bare = world
    _approve(repo, LONG_AGO)
    _save(repo, "old")
    git(repo, "update-ref", "-d", "refs/remotes/origin/main")
    assert not ownerstore.archive_old(open_core(repo))
    git(repo, "remote", "remove", "origin")                 # no remote at all: nobody else's
    assert ownerstore.archive_old(open_core(repo))


def test_only_an_old_approval_of_the_default_branch_is_archived(world: tuple[Path, Path]) -> None:
    repo, _bare = world
    _approve(repo, time.time() + 60)                        # new
    _save(repo, "new")
    assert not ownerstore.archive_old(open_core(repo)) and _errors(repo)
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    _approve(repo, LONG_AGO)                                # old, not saved in any commit
    assert not ownerstore.archive_old(open_core(repo))
    git(repo, "checkout", "-q", "-b", "side")
    _save(repo, "old, on another branch")
    assert not ownerstore.archive_old(open_core(repo))


def test_one_that_a_merge_commit_itself_added_is_archived(world: tuple[Path, Path]) -> None:
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--no-verify", "--allow-empty", "-m", "side")
    git(repo, "checkout", "-q", "main")
    git(repo, "commit", "-q", "--no-verify", "--allow-empty", "-m", "main")
    git(repo, "merge", "-q", "--no-commit", "--no-ff", "side")
    _approve(repo, LONG_AGO)
    _save(repo, "merged, with the approval")
    assert ownerstore.archive_old(open_core(repo))


def test_nothing_moves_while_a_merge_is_in_progress(world: tuple[Path, Path]) -> None:
    repo, _bare = world
    _approve(repo, LONG_AGO)
    _save(repo, "old")
    (repo / ".git" / "MERGE_HEAD").write_text(git(repo, "rev-parse", "HEAD"), "utf-8")
    assert not ownerstore.archive_old(open_core(repo))


def test_with_no_proof_kept_yet_nothing_is_old(world: tuple[Path, Path]) -> None:
    repo, _bare = world
    shutil.rmtree(IasoPaths(repo).owner_store())
    _approve(repo, LONG_AGO)
    _save(repo, "old")
    assert not ownerstore.archive_old(open_core(repo))
    assert len(premerge.owner_holds(repo, "origin/main")) == 1


@pytest.mark.parametrize("name", ["no-such-host.exe", "no-such-host.js"])
def test_an_agents_program_is_known_with_its_ending(tmp_path: Path, name: str) -> None:
    program = tmp_path / name
    program.write_text('#!/bin/sh\n"$@"\nexit $?\n', "utf-8")
    program.chmod(0o755)
    ask = ("from iaso import approvals; approvals.AGENTS = {'no-such-host'}; "
           "print(approvals._under_an_agent())")
    # Windows runs no such script; it does not say what runs above, so the answer is yes there too
    above = [] if sys.platform == "win32" else [str(program)]
    out = subprocess.run([*above, sys.executable, "-c", ask], text=True, check=True,
                         capture_output=True,
                         env={**os.environ, "PYTHONPATH": str(Path(premerge.__file__).parents[2])})
    assert out.stdout.strip() == "True"


def test_a_forged_approval_landed_with_the_merge_hold_off_is_held_at_the_push(
        world: tuple[Path, Path]) -> None:
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    _approve(repo, time.time() + 5)
    _save(repo, "forged")
    git(repo, "checkout", "-q", "main")
    git(repo, "config", "iaso.mergeHold", "false")
    git(repo, "merge", "-q", "--no-ff", "-m", "land side", "side")
    code, said = _push(repo, "main")
    assert code == 1 and "abababab.json says it is the owner's" in said


@pytest.mark.parametrize("other", ["rebases", "merges"])
@pytest.mark.parametrize("take_in", ["cherry-pick", "merge -q --no-verify --no-edit"])
def test_the_owners_approval_copied_from_their_other_machine_counts_once_it_lands(
        world: tuple[Path, Path], tmp_path: Path, take_in: str, other: str) -> None:
    """Same email on both: the copy is archived here, and the original counts once pushed."""
    there, bare = world
    here = _clone(bare, tmp_path / "here")
    for key in ("user.email", "user.name"):
        git(here, "config", key, git(there, "config", key).strip())
    _approve(there, time.time() - 3600, proof=True)
    _save(there, "approved on the other machine")
    git(there, "push", "-q", "--no-verify", "origin", "main:feat")
    git(here, "fetch", "-q")
    ownerstore.record(here, {"note": "proof kept here from today only"})
    git(here, *take_in.split(), "origin/feat")
    assert _state(here) == "proposed"
    landing._commit(here, [], ownerstore.archive_old(open_core(here)), "0" * 40)
    git(here, "push", "-q", "--no-verify", "origin", "main")
    assert _state(here) == "proposed"
    git(there, "fetch", "-q")
    git(there, *(("rebase", "-q") if other == "rebases" else
                 ("merge", "-q", "--no-verify", "--no-edit")), "origin/main")
    head = git(there, "rev-parse", "HEAD").strip()
    landing.land(there, head, head)                         # puts it back, in its tidy commit
    assert "abababab" not in git(there, "status", "--short")
    assert not ownerstore.bring_back(open_core(there))
    code, said = _push(there, "main")
    assert code == 0, said
    assert not ownerstore.bring_back(open_core(here))       # no proof of it on this one
    git(here, "pull", "-q", "--no-verify", "origin", "main")
    assert _state(there) == _state(here) == "confirmed" and _errors(here) == []
    assert not ownerstore.archive_old(open_core(here))


def _archived_with_its_receipt(root: Path) -> None:
    """As another machine of the owner's leaves it, on the one that has the receipt."""
    _approve(root, LONG_AGO, proof=True)
    _save(root, "approval")
    names = [e.name for e in open_core(root).log_read("events", ["approval"])]
    assert log.archive(IasoPaths(root), names)
    _save(root, "archived")


def test_an_approval_put_back_stays_taken_back_by_the_owners_later_word(
        world: tuple[Path, Path]) -> None:
    repo, _bare = world
    _archived_with_its_receipt(repo)
    entry = log.append(IasoPaths(repo), "events", "revocation", {
        "by": "owner", "records": approval_items(open_core(repo), ["SR-001"])})
    ownerstore.record(repo, entry)
    _save(repo, "taken back")
    [kept] = IasoPaths(repo).log_kind_dir("approval").glob("archive*")
    kept.write_bytes(kept.read_bytes() * 2)                 # as a merge settled by hand leaves it
    assert len(ownerstore.bring_back(open_core(repo))) == 1
    assert _state(repo) == "proposed"


def test_landings_do_not_move_an_approval_to_and_fro(world: tuple[Path, Path]) -> None:
    """The compaction archives one whose records are all replaced: it is not put back."""
    repo, _bare = world
    _archived_with_its_receipt(repo)

    def lands(message: str) -> str:
        head = git(repo, "rev-parse", "HEAD").strip()
        (repo / "note.txt").write_text(message, encoding="utf-8")
        _save(repo, message)
        landing.land(repo, git(repo, "rev-parse", "HEAD").strip(), head)
        return git(repo, "log", "-1", "--format=%s", "--", ".iaso/log/approval") + git(
            repo, "ls-files", ".iaso/log/approval")

    back = lands("one")
    assert ".json\n" in back and back == lands("two")
    write_record(repo, "SR-002", "greets twice", statement="The tool greets twice.",
                 links=[{"kind": "supersedes", "to": "SR-001"}])
    away = lands("three")
    assert ".json\n" not in away and away == lands("four")
