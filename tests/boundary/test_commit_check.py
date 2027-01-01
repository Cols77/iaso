"""SR-539: every commit is checked for owner entries the owner store lacks, with no switch."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import git

from iaso import log, ownerstore
from iaso.boundary import premerge
from iaso.cli import main

pytestmark = pytest.mark.sr("SR-539")
ENTRY = ".iaso/log/approval/20261201T000000.00000{n}Z-ab.json"


def _entry(by: str = "owner", **more: str) -> dict:
    entry = {"v": 1, "kind": "approval", "at": "2026-12-01T00:00:00Z", "marker": "none",
             "payload": {"by": by, "ids": ["SR-001"], **more}, "prev": None}
    return {**entry, "digest": log.entry_digest(entry)}


def _write(repo: Path, name: str, text: str) -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")
    git(repo, "add", "-A", "-f")


def _commit(repo: Path) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "commit", "-q", "-m", "c"], cwd=repo, capture_output=True,
                          text=True, check=False)


@pytest.fixture
def hooked(repo: Path, monkeypatch) -> Path:
    """The hook as an install writes it, running this checkout's iaso."""
    monkeypatch.setenv("PYTHONPATH", str(Path(premerge.__file__).parents[2]))
    premerge.install_pre_commit_hook(repo, sys.executable)
    return repo


@pytest.mark.parametrize("hide", ["plain", "escaped", "binary", "switch"])
def test_a_forged_entry_is_held_at_commit_whatever_hides_it(hooked: Path, hide: str) -> None:
    text = json.dumps(_entry())
    if hide == "escaped":
        text = text.replace('"owner"', '"\\u006fwner"')
    elif hide == "binary":
        _write(hooked, ".gitattributes", "*.json binary\n")
    elif hide == "switch":     # the key of the switch this check once had
        git(hooked, "config", "--bool", "iaso.preCommitCheck", "false")
    _write(hooked, ENTRY.format(n=1), text + "\n")
    done = _commit(hooked)
    said = done.stdout + done.stderr
    assert done.returncode == 1 and "this commit is held" in said and ENTRY.format(n=1) in said


def test_a_forged_entry_in_place_of_a_removed_one_is_held(hooked: Path) -> None:
    """Git would call it a rename of the entry it resembles."""
    alike = "the same words " * 40
    _write(hooked, ENTRY.format(n=1), json.dumps(_entry("judge", note=alike)) + "\n")
    assert _commit(hooked).returncode == 0
    git(hooked, "config", "diff.renames", "true")
    (hooked / ENTRY.format(n=1)).unlink()
    _write(hooked, ENTRY.format(n=2), json.dumps(_entry(note=alike)) + "\n")
    assert git(hooked, "diff", "--cached", "--name-status").startswith("R")
    done = _commit(hooked)
    assert done.returncode == 1 and ENTRY.format(n=2) in done.stdout + done.stderr


@pytest.mark.parametrize("hide", ["cites an answer", "rewrites a saved entry"])
def test_an_invented_or_rewritten_approval_is_held(hooked: Path, hide: str) -> None:
    if hide == "rewrites a saved entry":
        real = _entry(note="theirs")
        ownerstore.record(hooked, real)
        _write(hooked, ENTRY.format(n=1), json.dumps(real) + "\n")
        assert _commit(hooked).returncode == 0
    _write(hooked, ENTRY.format(n=1), json.dumps(
        _entry("owner-answer" if hide == "cites an answer" else "owner")) + "\n")
    done = _commit(hooked)
    assert done.returncode == 1 and ENTRY.format(n=1) in done.stdout + done.stderr


def test_a_change_that_shows_no_owner_in_its_lines_is_held(hooked: Path) -> None:
    """A rejection citing an answer claims nothing; made an approval, it does."""
    first = {**_entry("owner-answer"), "kind": "rejection"}
    _write(hooked, ENTRY.format(n=1), json.dumps(first, indent=1) + "\n")
    assert _commit(hooked).returncode == 0
    _write(hooked, ENTRY.format(n=1), json.dumps(_entry("owner-answer"), indent=1) + "\n")
    assert _commit(hooked).returncode == 1


@pytest.mark.parametrize(("kind", "again"), [
    ("config", "makes the setting again in their own terminal"),
    ("waiver", "waives it again in their own terminal"),
    ("approval", "answers when iaso asks again")])
def test_a_refused_commit_says_what_to_do_next_and_that_works(hooked: Path, kind: str,
                                                              again: str) -> None:
    import re

    git(hooked, "checkout", "-q", "-b", "side")
    name = f".iaso/log/{kind}/20261201T000000.000001Z-ab.json"
    entry = {**_entry(), "kind": kind}
    _write(hooked, name, json.dumps({**entry, "digest": log.entry_digest(entry)}) + "\n")
    _write(hooked, "work.txt", "mine\n")
    done = _commit(hooked)
    said = done.stdout + done.stderr
    assert done.returncode == 1 and again in said
    [command] = re.findall("`iaso (.+?)`", said)
    git(hooked, "sparse-checkout", "set", "--no-cone", "/*", "!/.iaso/log/")   # a work copy
    assert main([*command.split(), "--root", str(hooked)]) == 0
    assert _commit(hooked).returncode == 0
    assert git(hooked, "show", "--name-only", "--format=").split() == ["work.txt"]


def test_a_forged_entry_in_the_first_commit_is_held(hooked: Path) -> None:
    git(hooked, "checkout", "-q", "--orphan", "fresh")
    _write(hooked, ENTRY.format(n=1), json.dumps(_entry()) + "\n")
    assert _commit(hooked).returncode == 1
    git(hooked, "rm", "-q", "--cached", ENTRY.format(n=1))
    assert _commit(hooked).returncode == 0


def test_the_owners_own_entry_is_committed(hooked: Path) -> None:
    entry = _entry()
    ownerstore.record(hooked, entry)
    _write(hooked, ENTRY.format(n=1), json.dumps(entry) + "\n")
    done = _commit(hooked)
    assert done.returncode == 0, done.stdout + done.stderr


def test_an_ordinary_commit_does_not_start_iaso(repo: Path) -> None:
    premerge.install_pre_commit_hook(repo, "/no/such/python")   # starting it fails the commit
    _write(repo, "a.txt", '"by": "owner"\n')
    _write(repo, ENTRY.format(n=1), json.dumps(_entry("judge", note="réponse")) + "\n")
    done = _commit(repo)
    assert done.returncode == 0, done.stderr
    _write(repo, ENTRY.format(n=2), json.dumps(_entry()) + "\n")
    assert _commit(repo).returncode != 0


def test_a_merge_finished_by_hand_is_not_held_on_what_the_other_side_has(hooked: Path) -> None:
    git(hooked, "checkout", "-q", "-b", "feat")
    _write(hooked, "f.txt", "f\n")
    assert _commit(hooked).returncode == 0
    git(hooked, "checkout", "-q", "main")
    _write(hooked, ENTRY.format(n=1), json.dumps(_entry()) + "\n")   # another machine's owner
    git(hooked, "commit", "-q", "--no-verify", "-m", "landed")
    git(hooked, "checkout", "-q", "feat")
    git(hooked, "merge", "-q", "--no-commit", "--no-ff", "main")
    _write(hooked, ENTRY.format(n=2), json.dumps(_entry()) + "\n")
    done = _commit(hooked)
    said = done.stdout + done.stderr
    assert done.returncode == 1 and ENTRY.format(n=2) in said and ENTRY.format(n=1) not in said
    git(hooked, "rm", "-q", "-f", ENTRY.format(n=2))
    assert _commit(hooked).returncode == 0


def test_no_command_switches_the_check_off(repo: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(repo)
    assert main(["config", "pre-commit", "off"]) == 2
    assert "pre-commit" in capsys.readouterr().err


def test_a_repository_adopted_earlier_gets_the_hook(repo: Path) -> None:
    hook = premerge.hook_path(repo, premerge.PRE_COMMIT)
    premerge.refresh_pre_commit_hook(repo)
    assert not hook.exists()                      # iaso's hooks are not here: not adopted
    premerge.install_hook(repo, sys.executable)
    premerge.refresh_pre_commit_hook(repo)
    now = premerge.pre_commit_hook_text(sys.executable)
    assert hook.read_text("utf-8") == now
    hook.write_text(f"#!/bin/sh\n{premerge.PRE_COMMIT_MARKER}\n"
                    '[ "$(git config --bool iaso.preCommitCheck)" = true ] || exit 0\n', "utf-8")
    premerge.refresh_pre_commit_hook(repo)
    assert hook.read_text("utf-8") == now
    hook.write_text(now.replace("--diff-filter=MT", "--diff-filter=M"), "utf-8")
    premerge.refresh_pre_commit_hook(repo)        # one that looks at added entries only
    assert hook.read_text("utf-8") == now
    hook.write_text("#!/bin/sh\necho mine\n", "utf-8")
    premerge.refresh_pre_commit_hook(repo)
    assert hook.read_text("utf-8") == "#!/bin/sh\necho mine\n"


@pytest.mark.parametrize("command", [["merge-check", "main", "--no-run"],
                                     ["context", "merge", "main"]])
def test_the_check_run_by_hand_lists_and_holds_a_new_freeze_path(repo: Path, capsys,
                                                                 command: list[str]) -> None:
    git(repo, "checkout", "-q", "-b", "froze")
    _write(repo, ".iaso/config.yaml", "freeze:\n  - tests/mine\n")
    git(repo, "commit", "-q", "-m", "froze")
    code = main([*command, "--root", str(repo)])
    said = capsys.readouterr().out
    assert "new freeze path tests/mine: the owner's word does not cover it" in said
    assert command[0] != "merge-check" or (code == 1 and "nothing holds" not in said)


def test_where_the_check_only_warns_the_commit_goes_on_and_is_told(hooked: Path) -> None:
    from iaso import levels

    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("merge.owner-words: warn\n", encoding="utf-8")
    _write(hooked, ENTRY.format(n=1), json.dumps(_entry()) + "\n")
    done = _commit(hooked)
    assert done.returncode == 0 and "only a hint" in done.stdout + done.stderr
    assert levels.counts(hooked)["merge.owner-words"]["warn"] == 1
