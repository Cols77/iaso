"""SR-539: taking the owner's entry away brings an earlier word of theirs back in every other
clone, so it is held as a forged one is. Real hooks, a real remote."""

import io
import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from boundary.test_old_approvals import (  # noqa: F401
    _approve,
    _clone,
    _push,
    _save,
    _state,
    world,
)
from conftest import git

from iaso import log, ownerstore, words
from iaso.api import open_core
from iaso.boundary import landing, premerge, prepush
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


@pytest.mark.parametrize("trick", ["hides the off", "moves the on after it", "moves it by two"])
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
        late = open_core(repo).log_append("events", "calibration", {"note": "a real one"})
        last = json.loads((repo / ENTRIES / late.name).read_text("utf-8"))
        last["at"] = "2099-01-01T00:00:00Z"
        last["digest"] = log.entry_digest(last)
        (repo / ENTRIES / late.name).write_bytes(log.canonical_json(last))
        two = trick == "moves it by two"
        _plant(repo, "20990101T000000.000001Z-00000000.json", digest=entry[on]["prev"],
               at="2020-01-01T00:00:00Z" if two else "2099-01-01T00:00:00Z",
               prev=last["digest"] if two else None)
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


def _reworded(repo: Path, statement: str) -> None:
    record = open_core(repo).index()["SR-001"]
    path = repo / record.path
    path.write_text(path.read_text("utf-8").replace(record.fields["statement"], statement), "utf-8")


def _undone(repo: Path) -> tuple[str, str]:
    """The owner approves SR-001 and types the undo; both are on the remote's default branch."""
    record = open_core(repo).index()["SR-001"]
    items = {"records": [{"id": "SR-001", "hash": record.hash}]}
    was, log.OWNER_HOOK = log.OWNER_HOOK, True
    try:
        yes = open_core(repo).log_append("events", "approval", {**items, "by": "owner"}).name
    finally:
        log.OWNER_HOOK = was
    undo = open_core(repo).log_append("events", "revocation", {
        **items, "by": "undone", "via": "typed", "prompt_digest": "sha256:" + "a" * 64}).name
    _save(repo, "approved, then undone")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    return yes, undo


def test_an_undo_archived_with_its_approval_is_pushed_and_brings_nothing_back(
        world: tuple[Path, Path], tmp_path: Path) -> None:  # noqa: F811
    """What the landing does (DEC-1196); an earlier wording's approval still counts elsewhere."""
    repo, bare = world
    first = open_core(repo).index()["SR-001"].fields["statement"]
    _approve(repo, time.time() - 60, proof=True)
    _reworded(repo, "The tool greets twice.")
    yes, undo = _undone(repo)
    head = git(repo, "rev-parse", "HEAD").strip()
    landing.land(repo, head, head)
    live = {e.name for e in open_core(repo).log_read("events") if ":" not in e.name}
    assert not {yes, undo} & live and not ownerstore.bring_back(open_core(repo))
    assert git(repo, "status", "--porcelain", ".iaso/log/approval", ".iaso/log/revocation") == ""
    code, said = _push(repo, "main")
    assert code == 0, said
    other = _clone(bare, tmp_path / "other")
    for root in (repo, other):
        assert _state(root) == "unconfirmed-edit"       # the earlier wording's yes stands
        _reworded(root, first)
        assert _state(root) == "confirmed"


@pytest.mark.parametrize("left", ["the approval", "the approval, written otherwise",
                                  "nothing archived"])
def test_an_undo_taken_away_without_its_approval_archived_is_held(
        world: tuple[Path, Path], left: str) -> None:  # noqa: F811
    repo, _bare = world
    yes, undo = _undone(repo)
    git(repo, "checkout", "-q", "-b", "side")
    said = (repo / ENTRIES / yes).read_text("utf-8")
    if left == "nothing archived":
        for name in (yes, undo):
            (repo / ENTRIES / name).unlink()
    else:
        log.archive(open_core(repo).paths, [yes, undo])
        if "otherwise" in left:     # the same words to a reader, none a text search finds
            said = said.replace('"SR-001"', '"SR-\\u0030\\u0030\\u0031"').replace(
                "sha256:", "\\u0073ha256:")
        (repo / ENTRIES / yes).write_text(said, "utf-8")
    git(repo, "add", "-A", "-f")
    with pytest.raises(Exception, match="exit status 1"):
        git(repo, "commit", "-q", "-m", "gone")
    _save(repo, "gone")
    git(repo, "checkout", "-q", "main")
    code, told = _push(repo, "side:main")
    assert code == 1 and undo in told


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
    typed = "/iaso auto-approve on"
    digest = sha256_text(typed)
    open_core(repo).log_append("events", "prompt", {"digest": digest, "session": "s"})
    judgecmd.auto_approve_typed(open_core(repo), True, prompt_digest=digest, quote=typed)
    now = owner_config(open_core(repo).events(), repo)
    assert now and (now["min_probability"], now["min_confidence"]) == (0.9, "high")


def test_a_push_is_compared_with_what_the_remote_says_it_has(
        world: tuple[Path, Path], tmp_path: Path) -> None:  # noqa: F811
    """The off landed from another clone, and this one took it in by the remote's address."""
    repo, bare = world
    other = _clone(bare, tmp_path / "other")
    _set(other, evaluatorpref.ALWAYS)
    off = _set(other, evaluatorpref.ASK)
    _save(other, "on, then off")
    git(other, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q", "--no-tags", "--refmap=", str(bare), "main")
    git(repo, "checkout", "-q", "-b", "side", "FETCH_HEAD")
    (repo / ENTRIES / off).unlink()
    _save(repo, "gone")
    git(repo, "checkout", "-q", "main")
    code, said = _push(repo, "side:main")
    assert code == 1 and off in said


@pytest.mark.parametrize("default", ["main", "side"])
def test_a_branch_that_takes_main_in_without_its_entries_is_held(
        world: tuple[Path, Path], default: str) -> None:  # noqa: F811
    """The remote's own site could merge it, with no check of iaso's, whatever branch the
    project's file calls the default one here."""
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work")
    git(repo, "push", "-q", "--no-verify", "origin", "side")
    git(repo, "checkout", "-q", "main")
    _, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "side")
    git(repo, "merge", "-q", "--no-verify", "-s", "ours", "-m", "main", "main")
    config = repo / ".iaso" / "config.yaml"
    config.write_text(config.read_text("utf-8") + f"\nmerge:\n  default_base: {default}\n", "utf-8")
    code, said = _push(repo, "side")
    assert code == 1 and off in said


def test_git_replace_hides_no_forged_entry(world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    name = open_core(repo).log_append("events", "config", {
        evaluatorpref.KEY: evaluatorpref.ALWAYS, "by": "owner"}).name
    (repo / "empty").write_text("{}\n", "utf-8")
    git(repo, "add", "-A", "-f")
    git(repo, "replace", *(git(repo, "rev-parse", f":{f}").strip()
                           for f in ((ENTRIES / name).as_posix(), "empty")))
    with pytest.raises(Exception, match="exit status 1"):
        git(repo, "commit", "-q", "-m", "forged")
    _save(repo, "forged")
    code, said = _push(repo, "main")
    assert code == 1 and name in said


def test_a_file_name_git_writes_otherwise_is_no_entry(world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    _on, off = _on_then_off(repo)
    real = repo / ENTRIES / off
    real.with_name("20200101T000000.000001Z-00000000.json").symlink_to(real)
    if sys.platform != "win32":     # it refuses such a name
        shutil.copy(real, real.with_name(real.name + "\n"))
        folder = repo / ENTRIES / "aaa\n"
        folder.mkdir()
        shutil.copy(real, folder / real.name)
    (repo / ENTRIES / "aab").symlink_to(real.parent)
    names = [e.name for e in open_core(repo).log_read("events", ["config"])]
    assert off in names and len(names) == 2


def test_words_filed_under_another_texts_digest_are_not_the_owners(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    core = open_core(repo)
    for text in ("/iaso auto-approve off", "something else"):
        core.log_append("events", "owner-words", {
            "digest": sha256_text("/iaso auto-approve off"), "field": "quote", "text": text})
    held = words.held(open_core(repo))
    assert held[sha256_text("/iaso auto-approve off")] == "/iaso auto-approve off"


@pytest.mark.parametrize("line,held", [("{name} working-tree-encoding=UTF-16LE", True),
                                       ("*.json working-tree-encoding=UTF-16LE", True),
                                       ("*.rc working-tree-encoding=UTF-16LE", False),
                                       ("res/app.rc working-tree-encoding=UTF-16LE", False),
                                       ("# no working-tree-encoding here", False)])
def test_a_line_that_makes_entries_unreadable_elsewhere_is_held(
        world: tuple[Path, Path], line: str, held: bool) -> None:  # noqa: F811
    repo, _bare = world
    _on, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "-b", "side")
    (repo / ".gitattributes").write_text(line.format(name=Path(off).name) + "\n", "utf-8")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "--no-verify", "-m", "attributes")
    git(repo, "checkout", "-q", "main")
    assert ("no longer read" in _push(repo, "side:main")[1]) is held


def test_a_branch_with_two_starting_points_drops_nothing(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work")
    git(repo, "checkout", "-q", "main")
    _, off = _on_then_off(repo)
    landed = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "side in", "side")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    git(repo, "checkout", "-q", "side")
    git(repo, "merge", "-q", "--no-verify", "-s", "ours", "-m", "main in", landed)
    code, said = _push(repo, "side")
    assert code == 1 and off in said


def test_the_projects_file_does_not_say_which_branch_is_the_main_one(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    _, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "-b", "side")
    (repo / ENTRIES / off).unlink()
    _save(repo, "gone")
    git(repo, "checkout", "-q", "main")
    config = repo / ".iaso" / "config.yaml"
    config.write_text(config.read_text("utf-8") + "\nmerge:\n  default_base: other\n", "utf-8")
    code, said = _push(repo, "side:main")
    assert code == 1 and off in said


def test_a_colleagues_approval_taken_in_and_archived_since_holds_no_push(
        world: tuple[Path, Path], tmp_path: Path) -> None:  # noqa: F811
    """A branch pushed before took main in with it; a landing then archived it on main."""
    repo, bare = world
    git(repo, "checkout", "-q", "-b", "feat")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work")
    git(repo, "push", "-q", "--no-verify", "origin", "feat")
    other = _clone(bare, tmp_path / "other")
    _approve(other, time.time() - 60)
    _save(other, "their approval")
    git(other, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    git(repo, "merge", "-q", "--no-verify", "-m", "main in", "origin/main")
    core = open_core(other)
    log.archive(core.paths, [e.name for e in core.log_read("events", ["approval"])])
    _save(other, "archived")
    git(other, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    assert "says it is the owner's" not in _push(repo, "feat")[1]


def test_an_encoding_line_main_has_already_holds_no_branch_that_takes_main_in(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    git(repo, "checkout", "-q", "-b", "side")
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "work")
    git(repo, "push", "-q", "--no-verify", "origin", "side")
    git(repo, "checkout", "-q", "main")
    (repo / ".gitattributes").write_text("docs/* working-tree-encoding=UTF-16LE\n", "utf-8")
    git(repo, "add", ".gitattributes")
    git(repo, "commit", "-q", "--no-verify", "-m", "attributes")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "checkout", "-q", "side")
    git(repo, "merge", "-q", "--no-verify", "-m", "main in", "main")
    assert "no longer read" not in _push(repo, "side")[1]


def test_an_entry_too_deep_to_read_here_is_held(world: tuple[Path, Path]) -> None:  # noqa: F811
    """A newer Python reads deeper than an older one, so the entry could count elsewhere."""
    repo, _bare = world
    deep = repo / ENTRIES / "config" / "20260101T000000.000001Z-00000000.json"
    deep.parent.mkdir(parents=True, exist_ok=True)
    deep.write_text('{"by":"owner","x":' + "[" * 200_000 + "]" * 200_000 + "}", "utf-8")
    _save(repo, "deep")
    code, said = _push(repo, "main")
    assert code == 1 and deep.name in said and "cannot be read here" in said
    held = deep.read_text("utf-8")      # nor after a push of one that reads like iaso's own mark
    deep.write_text('{"unreadab\\u006ce":true}', "utf-8")
    _save(repo, "mark")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    deep.write_text(held, "utf-8")
    _save(repo, "deep again")
    assert deep.name in _push(repo, "main:side")[1]


def test_a_remote_of_another_name_counts_too(world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    _, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "-b", "side")
    (repo / ENTRIES / off).unlink()
    _save(repo, "gone")
    git(repo, "remote", "rename", "origin", "upstream")
    done = subprocess.run(["git", "push", "upstream", "side"], cwd=repo, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 1 and off in done.stdout


def test_another_remote_vouches_for_no_entry(world: tuple[Path, Path]) -> None:  # noqa: F811
    """An agent can add one that holds anything, this repository itself even."""
    repo, _bare = world
    name = open_core(repo).log_append("events", "config", {
        evaluatorpref.KEY: evaluatorpref.ALWAYS, "by": "owner"}).name
    _save(repo, "forged")
    git(repo, "remote", "add", "me", ".")
    git(repo, "fetch", "-q", "me")
    code, said = _push(repo, "main:side")
    assert code == 1 and name in said


def _forged(repo: Path) -> str:
    name = open_core(repo).log_append("events", "config", {
        evaluatorpref.KEY: evaluatorpref.ALWAYS, "by": "owner"}).name
    _save(repo, "forged")
    return name


@pytest.mark.parametrize("to", ["side", "main"])
def test_a_pushed_name_with_spaces_is_checked_too(
        world: tuple[Path, Path], to: str) -> None:  # noqa: F811
    """git hands the hook the words the push names the commit by, spaces included."""
    repo, _bare = world
    name = _forged(repo)
    git(repo, "commit", "-q", "--allow-empty", "--no-verify", "-m", "p q r")
    code, said = _push(repo, f"HEAD^{{/p q r}}:refs/heads/{to}")
    assert code == 1 and name in said


def test_a_comparison_git_cannot_make_is_held(
        world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    repo, _bare = world
    name = _forged(repo)
    git(repo, "config", "diff.orderFile", "/nonexistent")     # git diff alone reads it
    code, said = _push(repo, "main:side")
    assert code == 1 and name in said
    real = premerge._git
    for kind in ("AMT", "MTD"):                         # entries added, entries taken away
        monkeypatch.setattr(premerge, "_git", lambda root, *args, lost=kind, **kw: (
            None if f"--diff-filter={lost}" in args else real(root, *args, **kw)))   # timed out
        held = premerge.owner_entries(repo, "HEAD", "HEAD")
        assert len(held) == 1 and "could not compare" in next(iter(held.values()))


# ---- who vouches at a push: the remote it goes to, asked at that moment ---------------------


@pytest.mark.parametrize("way", ["its copy here moved", "fetched from here", "asked elsewhere"])
def test_only_the_remote_itself_says_what_its_main_branch_holds(
        world: tuple[Path, Path], way: str) -> None:  # noqa: F811
    repo, bare = world
    name = _forged(repo)
    if way == "its copy here moved":
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    elif way == "fetched from here":
        git(repo, "remote", "set-url", "origin", ".")
        git(repo, "fetch", "-q", "origin")
        git(repo, "remote", "set-url", "origin", str(bare))
    else:                                       # the push goes there, the question here
        git(repo, "config", f"url.{repo}.insteadOf", str(bare))
        git(repo, "config", f"url.{bare}.pushInsteadOf", str(bare))
    code, said = _push(repo, "main:side")
    assert code == 1 and ("a git setting here" if way == "asked elsewhere" else name) in said
    assert "side" not in git(bare, "branch")


def _colleague(world: tuple[Path, Path]) -> str:  # noqa: F811
    """Another's entry, on the remote's main branch by their own push; ``side`` starts before."""
    repo, _bare = world
    git(repo, "branch", "side")
    name = _forged(repo)
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "fetch", "-q")
    git(repo, "checkout", "-q", "side")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "take main", "main")
    return name


def test_a_shared_remote_of_any_name_vouches(world: tuple[Path, Path]) -> None:  # noqa: F811
    _colleague(world)
    repo, _bare = world
    git(repo, "remote", "rename", "origin", "upstream")
    done = subprocess.run(["git", "push", "upstream", "side"], cwd=repo, capture_output=True,
                          text=True, check=False)
    assert done.returncode == 0, done.stdout


def test_a_fork_left_behind_is_held_and_says_to_update_it(
        world: tuple[Path, Path], tmp_path: Path) -> None:  # noqa: F811
    repo, bare = world
    name = _colleague(world)
    fork = tmp_path / "fork.git"
    git(repo, "clone", "-q", "--bare", str(bare), str(fork))
    git(fork, "update-ref", "refs/heads/main", "main~1")
    git(repo, "remote", "set-url", "origin", str(fork))
    code, said = _push(repo, "side")
    assert code == 1 and name in said and "update the fork" in said
    git(fork, "update-ref", "refs/heads/main", git(repo, "rev-parse", "main").strip())
    assert _push(repo, "side")[0] == 0


def test_a_remote_that_cannot_be_asked_holds_the_push_and_one_ahead_does_not(
        world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch,  # noqa: F811
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo, bare = world
    _colleague(world)
    other = tmp_path / "colleague"
    git(repo, "clone", "-q", str(bare), str(other))
    git(other, "-c", "user.name=c", "-c", "user.email=c@example.com", "commit", "-q",
        "--allow-empty", "-m", "later")
    git(other, "push", "-q", "origin", "main")
    refs = git(repo, "for-each-ref")
    assert _hook(repo, str(tmp_path / "gone"), monkeypatch) == 1
    said = capsys.readouterr().out
    assert "could not be asked" in said and "takes it out" not in said      # it may be a real one
    assert _hook(repo, str(bare), monkeypatch) == 0         # its later commit is brought here,
    assert git(repo, "for-each-ref") == refs                # and no branch of this clone moves


def _hook(repo: Path, url: str, monkeypatch: pytest.MonkeyPatch, sha: str = "") -> int:
    from iaso.boundary import cli

    line = f"HEAD {sha or git(repo, 'rev-parse', 'HEAD').strip()} refs/heads/new {prepush.ZERO}"
    monkeypatch.setattr(sys, "stdin", io.StringIO(f"{line}\n{line.replace('new', 'two')}\n"))
    return cli._check_push(open_core(repo), False, url)


def test_the_remote_is_asked_once_a_push_and_never_for_a_branch_taken_away(
        world: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    repo, bare = world
    asked: list[str] = []
    monkeypatch.setattr(prepush, "remote_main",
                        lambda root, url, base: (asked.append(url) or "", ""))
    _hook(repo, str(bare), monkeypatch, sha=prepush.ZERO)
    assert asked == []
    _hook(repo, str(bare), monkeypatch)
    assert asked == [str(bare)]


@pytest.mark.parametrize("pushed", ["new", "known"])
@pytest.mark.parametrize("copy", ["moved back", "gone"])
def test_an_entry_taken_away_is_seen_whatever_this_clones_copy_says(
        world: tuple[Path, Path], pushed: str, copy: str) -> None:  # noqa: F811
    repo, _bare = world
    before = git(repo, "rev-parse", "HEAD").strip()
    _on, off = _on_then_off(repo)
    git(repo, "checkout", "-q", "-b", "side")
    if pushed == "known":
        git(repo, "push", "-q", "--no-verify", "origin", f"{before}:refs/heads/side")
    (repo / ENTRIES / off).unlink()
    _save(repo, "without it")
    git(repo, "update-ref", *(("refs/remotes/origin/main", before) if copy == "moved back"
                              else ("-d", "refs/remotes/origin/main")))
    code, said = _push(repo, "side")
    assert code == 1 and off in said


def test_a_new_freeze_path_on_a_new_branch_is_held(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    with (repo / ".iaso" / "config.yaml").open("a", encoding="utf-8") as fh:
        fh.write("\nfreeze: [src/**]\n")
    _save(repo, "freeze")
    code, said = _push(repo, "main:newbranch")
    assert code == 1 and "new freeze path src/**" in said


def test_a_freeze_path_the_remotes_main_branch_has_is_not_new(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    git(repo, "branch", "side")
    git(repo, "push", "-q", "--no-verify", "origin", "side")
    with (repo / ".iaso" / "config.yaml").open("a", encoding="utf-8") as fh:
        fh.write("\nfreeze: [src/**]\n")
    _save(repo, "freeze, agreed")
    git(repo, "push", "-q", "--no-verify", "origin", "main")
    git(repo, "checkout", "-q", "side")
    git(repo, "merge", "-q", "--no-verify", "--no-ff", "-m", "take main", "main")
    code, said = _push(repo, "side")
    assert code == 0, said


def test_no_setting_here_names_another_program_to_answer_for_the_remote(
        world: tuple[Path, Path], tmp_path: Path) -> None:  # noqa: F811
    repo, bare = world
    _forged(repo)
    url, mine = bare.as_uri(), (tmp_path / "mine.git").as_posix()
    git(repo, "clone", "-q", "--bare", str(repo), mine)
    git(repo, "remote", "set-url", "origin", url)
    git(repo, "config", f"remote.{url}.url", url)
    git(repo, "config", f"remote.{url}.uploadpack", f"git-upload-pack '{mine}' #")
    code, said = _push(repo, "main:side")
    assert code == 1 and "a git setting here" in said


def test_a_remote_whose_head_points_nowhere_is_read_at_its_main_branch(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, bare = world
    _colleague(world)
    git(bare, "symbolic-ref", "HEAD", "refs/heads/never")
    assert _push(repo, "side")[0] == 0
    name = _forged(repo)
    git(repo, "push", "-q", "--no-verify", "origin", "HEAD:refs/heads/x/HEAD")
    code, said = _push(repo, "side")                        # a branch only named like it
    assert code == 1 and name in said


def test_an_older_push_hook_keeps_its_check_until_it_is_rewritten(
        world: tuple[Path, Path]) -> None:  # noqa: F811
    repo, _bare = world
    path = prepush.hook_path(repo)
    new = path.read_text(encoding="utf-8")
    old = new.replace(prepush.TO_URL, "")
    assert old != new
    path.write_text(old, encoding="utf-8")
    _forged(repo)
    assert _push(repo, "main:side")[0] == 1                 # held as today
    prepush.refresh_pre_push_hook(repo)
    assert path.read_text(encoding="utf-8") == new
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    prepush.refresh_pre_push_hook(repo)                     # another tool's is left
    assert path.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n"
