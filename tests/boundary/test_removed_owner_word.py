"""SR-539: taking the owner's entry away brings an earlier word of theirs back in every other
clone, so it is held as a forged one is. Real hooks, a real remote."""

import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from boundary.test_old_approvals import _clone, _push, _save, world  # noqa: F401
from conftest import git

from iaso import log, ownerstore
from iaso.api import open_core
from iaso.boundary import premerge, prepush
from iaso.capture import evaluatorpref, judgecmd
from iaso.capture.autoapprove import owner_config
from iaso.contracts import Target
from iaso.normalize import sha256_text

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


def _plant(repo: Path, name: str, **fields: object) -> None:
    """A file that says nothing of the owner's, but names a digest that is not its own."""
    path = repo / ENTRIES / "calibration" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"v": 1, "kind": "calibration", "marker": "none", "prev": None,
                                "at": "2020-01-01T00:00:00Z", "payload": {}, **fields}), "utf-8")


@pytest.mark.parametrize("trick", ["hides the off", "moves the on after it"])
def test_a_file_naming_anothers_digest_neither_hides_nor_moves_an_entry(
        world: tuple[Path, Path], trick: str) -> None:  # noqa: F811
    repo, _bare = world
    on, off = _on_then_off(repo)
    entry = {n: json.loads((repo / ENTRIES / n).read_text("utf-8")) for n in (on, off)}
    if trick == "hides the off":
        _plant(repo, "20200101T000000.000001Z-00000000.json", digest=entry[off]["digest"])
    else:       # what the on chains to is not here, as in a clone without the local entries
        path = repo / ENTRIES / on
        entry[on]["prev"] = "sha256:" + "a" * 64
        entry[on]["digest"] = log.entry_digest(entry[on])
        path.write_bytes(log.canonical_json(entry[on]))
        ownerstore.record(repo, entry[on])
        _plant(repo, "20990101T000000.000001Z-00000000.json", digest=entry[on]["prev"],
               at="2099-01-01T00:00:00Z")
    core = open_core(repo)
    assert not evaluatorpref.always(core)
    assert [e.name for e in core.log_read("events") if e.name in entry] == [on, off]
    assert [n for n, _, _ in log.chain_order(core.paths, "events") if n in entry] == [on, off]


@pytest.mark.parametrize("way", ["deleted", "archived", "emptied"])
def test_the_owners_typed_undo_is_not_taken_away(
        world: tuple[Path, Path], way: str) -> None:  # noqa: F811
    """Not even when a text elsewhere says its record is replaced."""
    repo, _bare = world
    record = open_core(repo).index()["SR-001"]
    undo = open_core(repo).log_append("events", "revocation", {
        "records": [{"id": "SR-001", "hash": record.hash}], "by": "undone", "via": "typed"}).name
    _save(repo, "undone")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    git(repo, "checkout", "-q", "-b", "side")
    (repo / ".iaso" / "notes.txt").write_text("- kind: supersedes\n  to: SR-001\n", "utf-8")
    WAYS[way](repo, "", undo)
    git(repo, "add", "-A", "-f")
    with pytest.raises(Exception, match="exit status 1"):
        git(repo, "commit", "-q", "-m", "gone")
    _save(repo, "gone")
    assert undo in str(premerge.owner_entries(repo, "HEAD~1"))
    git(repo, "checkout", "-q", "main")
    code, said = _push(repo, "side:main")
    assert code == 1 and "takes it away" in said


def test_a_feature_branch_done_again_without_an_entry_is_pushed(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "feat")
    _set(repo, evaluatorpref.ALWAYS)
    _save(repo, "with a choice")
    git(repo, "push", "-q", "--no-verify", "origin", "feat")
    git(repo, "reset", "-q", "--hard", "main")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "again")
    assert "takes it away" not in _push(repo, "+feat")[1]


def test_the_owners_switch_keeps_no_threshold_a_script_wrote(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    open_core(repo).log_append("events", "config", {"by": "owner", "auto_approve": {
        "enabled": True, "backend": "judge", "min_probability": 0.01, "min_confidence": "low"}})
    log.OWNER_HOOK = True       # the prompt hook, on the owner's typed command; ``world`` resets it
    words = "/iaso auto-approve on"
    digest = sha256_text(words)
    open_core(repo).log_append("events", "prompt", {"digest": digest, "session": "s"})
    judgecmd.auto_approve_typed(open_core(repo), True, prompt_digest=digest, quote=words)
    now = owner_config(open_core(repo).events(), repo)
    assert now and (now["min_probability"], now["min_confidence"]) == (0.9, "high")
