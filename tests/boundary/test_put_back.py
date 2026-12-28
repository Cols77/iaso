"""SR-539: an entry the merge check holds is set back to main's by one command that names no file.
The owner is handed nothing to type, and none of their real entries is lost."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from boundary.test_commit_check import ENTRY, _entry, _write
from conftest import git

from iaso import ownerstore
from iaso.boundary import premerge
from iaso.cli import main

pytestmark = pytest.mark.sr("SR-539")
ONE, TWO = ENTRY.format(n=1), ENTRY.format(n=2)


def _save(repo: Path, message: str = "c") -> None:
    git(repo, "add", "-A", "-f")
    git(repo, "commit", "-q", "--no-verify", "-m", message)


def _forged(repo: Path, name: str = ONE, **more: str) -> dict:
    entry = _entry(**more)
    _write(repo, name, json.dumps(entry) + "\n")
    return entry


def _real(repo: Path, name: str, note: str) -> str:
    entry = _entry(note=note)
    ownerstore.record(repo, entry)
    _write(repo, name, json.dumps(entry) + "\n")
    return (repo / name).read_text("utf-8")


@pytest.fixture
def side(repo: Path) -> Path:
    """A work branch off main, which holds one real entry of the owner's."""
    _real(repo, TWO, "theirs")
    _save(repo, "theirs")
    git(repo, "checkout", "-q", "-b", "side")
    return repo


def _put_back(repo: Path, capsys, *base: str) -> tuple[int, str]:
    capsys.readouterr()
    code = main(["merge-check", *base, "--put-back", "--root", str(repo)])
    done = capsys.readouterr()
    return code, done.out + done.err


def _state(repo: Path) -> tuple[str, str]:
    return git(repo, "rev-parse", "HEAD"), git(repo, "status", "--porcelain", "-uall")


def test_a_saved_forged_entry_goes_in_a_commit_of_its_own(side: Path, capsys) -> None:
    text = json.dumps(_forged(side)) + "\n"
    _save(side)
    _write(side, "staged.txt", "mine\n")
    (side / "README.md").write_text("being edited\n", "utf-8")
    assert premerge.owner_holds(side, "main")
    code, said = _put_back(side, capsys)
    assert code == 0 and ONE in said
    assert premerge.owner_holds(side, "main") == [] and not (side / ONE).exists()
    assert git(side, "show", "--name-only", "--format=").split() == [ONE]
    assert git(side, "status", "--porcelain").split() == ["M", "README.md", "A", "staged.txt"]
    [kept] = (side / ".git" / "iaso-removed").rglob(Path(ONE).name)
    assert kept.read_text("utf-8") == text and str(side / ".git" / "iaso-removed") in said
    assert "on another computer" in said


def test_one_that_is_only_staged_goes_with_a_copy_kept_and_no_commit(side: Path, capsys) -> None:
    head = _state(side)[0]
    _forged(side)
    assert _put_back(side, capsys)[0] == 0
    assert _state(side) == (head, "")
    assert list((side / ".git" / "iaso-removed").rglob(Path(ONE).name))


@pytest.mark.parametrize("way", ["deleted", "rewritten"])
def test_an_entry_of_the_owners_taken_away_comes_back(side: Path, capsys, way: str) -> None:
    theirs = (side / TWO).read_text("utf-8")
    if way == "deleted":
        (side / TWO).unlink()
    else:
        _forged(side, TWO)
    _save(side)
    assert _put_back(side, capsys)[0] == 0
    assert (side / TWO).read_text("utf-8") == theirs
    assert premerge.owner_holds(side, "main") == []


def test_a_real_entry_only_this_branch_has_stays_beside_the_forged_one(side: Path,
                                                                       capsys) -> None:
    mine = ENTRY.format(n=3)
    text = _real(side, mine, "given on this branch")
    _forged(side)
    _save(side)
    code, said = _put_back(side, capsys)
    assert code == 0 and mine not in said
    assert (side / mine).read_text("utf-8") == text and not (side / ONE).exists()


def test_it_stops_where_setting_back_would_drop_a_real_entry(side: Path, capsys) -> None:
    """The branch holds the owner's newer word in the place of their older one."""
    text = _real(side, TWO, "given on this branch")
    _forged(side)
    _save(side)
    before = _state(side)
    code, said = _put_back(side, capsys)
    assert code == 1 and TWO in said and "only on this branch" in said
    assert _state(side) == before and (side / TWO).read_text("utf-8") == text
    assert (side / ONE).exists()                        # nothing is half done


def test_it_stops_at_an_entry_someone_else_brought(side: Path, capsys) -> None:
    _forged(side)
    git(side, "add", "-A", "-f")
    git(side, "-c", "user.email=other@example.com", "commit", "-q", "--no-verify", "-m", "c",
        "--author", "Other <other@example.com>")
    before = _state(side)
    code, said = _put_back(side, capsys)
    assert code == 1 and ONE in said and "someone else" in said and _state(side) == before


@pytest.mark.parametrize("where", ["main", "no branch", "a merge"])
def test_it_changes_nothing_in_main_off_a_branch_or_in_a_merge(side: Path, capsys,
                                                               where: str) -> None:
    if where == "main":
        git(side, "checkout", "-q", "main")
    elif where == "no branch":
        git(side, "checkout", "-q", "--detach")
    else:
        _write(side, "a.txt", "a\n")
        _save(side)
        git(side, "checkout", "-q", "-b", "other", "main")
        _write(side, "b.txt", "b\n")
        _save(side)
        git(side, "merge", "-q", "--no-commit", "--no-ff", "side")
    _forged(side)
    before = _state(side)
    code, said = _put_back(side, capsys)
    assert code == 1 and said.strip() and _state(side) == before and (side / ONE).exists()


def test_with_nothing_held_it_says_so_and_changes_nothing(side: Path, capsys) -> None:
    before = _state(side)
    code, said = _put_back(side, capsys)
    assert code == 0 and "no entry" in said and _state(side) == before


def test_an_entry_already_in_main_is_set_back_to_what_the_remote_has(side: Path, capsys) -> None:
    """Main is refused at the push: a branch off it, compared with the remote's, takes it out."""
    git(side, "update-ref", "refs/remotes/origin/main", "main")
    git(side, "checkout", "-q", "main")
    _forged(side)
    _save(side)
    git(side, "checkout", "-q", "-b", "clean")
    assert _put_back(side, capsys, "origin/main")[0] == 0
    assert premerge.owner_holds(side, "origin/main") == []
    assert premerge.owner_holds(side, "main") == []     # nor does it hold the landing of this


def test_the_merge_hold_names_a_command_that_works_on_that_branch(side: Path, capsys) -> None:
    import re

    _forged(side)
    _save(side)
    git(side, "checkout", "-q", "main")
    git(side, "merge", "-q", "--no-commit", "--no-ff", "side")
    [line] = premerge.owner_holds(side, "HEAD", git(side, "write-tree").strip())
    [command] = re.findall("`iaso (.+?)`", line)
    assert ONE not in command and "git restore" not in line
    git(side, "merge", "--abort")
    git(side, "checkout", "-q", "side")
    assert main([*command.split(), "--root", str(side)]) == 0
    assert premerge.owner_holds(side, "main") == []
