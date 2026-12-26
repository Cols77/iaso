"""SR-539: taking the owner's entry away brings an earlier word of theirs back in every other
clone, so it is held as a forged one is. Real hooks, a real remote."""

import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from boundary.test_old_approvals import _clone, _push, _save, world  # noqa: F401
from conftest import git

from iaso import log
from iaso.api import open_core
from iaso.boundary import premerge, prepush
from iaso.capture import evaluatorpref
from iaso.contracts import Target

pytestmark = pytest.mark.sr("SR-539")
ENTRIES = Path(".iaso") / "log"


def _set(repo: Path, value: str) -> str:
    """The owner's own choice: their hook writes it, so it has proof."""
    was, log.OWNER_HOOK = log.OWNER_HOOK, True
    try:
        return open_core(repo).log_append("events", "config",
                                          {evaluatorpref.KEY: value, "by": "owner"}).name
    finally:
        log.OWNER_HOOK = was


def _on_then_off(repo: Path) -> tuple[str, str]:
    names = _set(repo, evaluatorpref.ALWAYS), _set(repo, evaluatorpref.ASK)
    _save(repo, "on, then off")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    return names


WAYS: dict[str, Callable[[Path, str, str], object]] = {
    "deleted": lambda repo, on, off: (repo / ENTRIES / off).unlink(),
    "archived": lambda repo, on, off: log.archive(open_core(repo).paths, [off]),
    "emptied": lambda repo, on, off: (repo / ENTRIES / off).write_text("{}\n", "utf-8"),
    "overwritten": lambda repo, on, off: shutil.copy(repo / ENTRIES / on, repo / ENTRIES / off),
    "renamed": lambda repo, on, off: (repo / ENTRIES / off).rename(
        repo / ENTRIES / off.replace("/2", "/1")),
}


@pytest.mark.parametrize("way", WAYS)
def test_an_owners_off_taken_away_is_held_at_commit_and_push(
        world: tuple[Path, Path], tmp_path: Path, way: str) -> None:  # noqa: F811
    repo, bare = world
    on, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "-b", "side")
    WAYS[way](repo, on, off)
    git(repo, "add", "-A", "-f")
    tree = git(repo, "write-tree").strip()
    held = premerge.owner_entries(repo, "HEAD", tree)
    assert any(off in line and "takes it away" in line for line in held.values())
    premerge.install_pre_commit_hook(repo, sys.executable)
    with pytest.raises(Exception, match="exit status 1"):
        git(repo, "commit", "-q", "-m", "gone")
    git(repo, "commit", "-q", "--no-verify", "-m", "gone")
    git(repo, "checkout", "-q", "main")
    code, said = _push(repo, "side:main")
    assert code == 1 and "takes it away" in said
    assert not evaluatorpref.always(open_core(_clone(bare, tmp_path / "other")))


def test_a_branch_that_is_only_behind_takes_nothing_away(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    git(repo, "branch", "side")
    _on_then_off(repo)
    git(repo, "checkout", "-q", "side")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work")
    prepush.install_pre_push_hook(repo, sys.executable)
    assert "takes it away" not in _push(repo, "side")[1]


@pytest.mark.parametrize("replaced", [True, False])
def test_an_approval_is_archived_only_once_its_record_is_replaced(
        world: tuple[Path, Path], replaced: bool) -> None:  # noqa: F811
    """A landing moves it then, and that push goes through."""
    repo, _bare = world
    core = open_core(repo)
    old = core.write_record("decision", {"title": "Old", "statement": "Old"}, "")
    was, log.OWNER_HOOK = log.OWNER_HOOK, True
    entry = core.log_append("events", "approval", {
        "by": "owner", "records": [{"id": old.id, "hash": old.hash}]})
    log.OWNER_HOOK = was
    if replaced:
        new = open_core(repo).write_record("decision", {"title": "New", "statement": "New"}, "")
        open_core(repo).add_link(new.id, "supersedes", Target(record=old.id))
    _save(repo, "approved")
    log.archive(open_core(repo).paths, [entry.name])
    _save(repo, "archived")
    assert bool(premerge.owner_entries(repo, "HEAD~1")) is not replaced
