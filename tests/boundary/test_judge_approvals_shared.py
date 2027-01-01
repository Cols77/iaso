"""SR-537, SR-539: an approval of the judge's rests on an answer that never leaves the owner's
machine. Another copy counts it once the shared main branch holds it, as far as that copy has
fetched; the merge and the push check that the judge gave it."""

from __future__ import annotations

import io
import sys
from pathlib import Path

import pytest
from conftest import git
from understand import test_judge_cascade
from understand.test_cascade_fast_track import decision_model_approval, judged, write
from understand.test_judge_cascade import configure
from understand.test_round_approval import model_says, owner_answers, state

from iaso import cli, levels, log
from iaso.api import open_core
from iaso.approvals import approval_items
from iaso.boundary import premerge
from iaso.understand import tidy

world = test_judge_cascade.world


@pytest.fixture(autouse=True)
def no_owner_hook(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only the judge's worker leaves a receipt here."""
    monkeypatch.setattr(log, "OWNER_HOOK", False)


def save(root: Path, *kinds: str) -> None:
    """Commit the entries that travel; the owner's answers stay here."""
    git(root, "add", "-f", *(f".iaso/log/{kind}" for kind in kinds))
    git(root, "commit", "-qm", "entries")


@pytest.fixture(params=["auto-judge", "auto-model"])
def owners(world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,  # noqa: F811
           request: pytest.FixtureRequest) -> Path:
    """The owner's machine: SR-001 approved on their answer, saved on the branch ``work`` and
    pushed there; the shared main branch has the record only."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    configure(world)
    git(world, "add", "-A", ".iaso/intents", ".iaso/requirements", ".iaso/config.yaml")
    git(world, "commit", "-qm", "records")
    git(tmp_path, "init", "-q", "--bare", "-b", "main", "shared.git")
    git(world, "remote", "add", "origin", str(tmp_path / "shared.git"))
    git(world, "push", "-q", "--no-verify", "origin", "main")
    git(world, "checkout", "-qb", "work")
    digest = owner_answers(world, ["SR-001"])
    applied = decision_model_approval(
        open_core(world), "SR-001", "example-restatement", digest,
    ) if request.param == "auto-judge" else judged(
        open_core(world), ["SR-001"], model_says(("SR-001", 0.8, True)))[2]
    write(world, applied)
    assert state(world, "SR-001") == ("confirmed", request.param)
    save(world, "approval")
    git(world, "push", "-q", "--no-verify", "origin", "work")
    return world


@pytest.fixture
def other(owners: Path, tmp_path: Path) -> Path:
    git(tmp_path, "clone", "-q", "-b", "work", str(tmp_path / "shared.git"), "other")
    return tmp_path / "other"


def land(root: Path) -> None:
    git(root, "push", "-q", "--no-verify", "origin", "HEAD:main", "HEAD:work")


@pytest.mark.sr("SR-710")
def test_it_counts_elsewhere_once_that_copy_has_seen_it_on_shared_main(
        owners: Path, other: Path) -> None:
    assert state(other, "SR-001")[0] == "proposed"          # on a branch only
    git(other, "branch", "-f", "main", "work")
    assert state(other, "SR-001")[0] == "proposed"          # nor on that copy's own main
    land(owners)
    assert state(other, "SR-001")[0] == "proposed"          # landed, not fetched yet
    running = open_core(other)          # a program that runs on, with its check already done
    assert running.status(["SR-001"])["SR-001"].confirmation == "proposed"
    git(other, "fetch", "-q")
    assert running.status(["SR-001"])["SR-001"].confirmation == "confirmed"
    assert state(other, "SR-001") == state(owners, "SR-001")
    git(other, "remote", "remove", "origin")
    assert state(other, "SR-001")[0] == "proposed"          # no remote, no shared main


@pytest.mark.sr("SR-710")
@pytest.mark.parametrize("later", [False, True])
def test_an_undo_holds_elsewhere_too_whenever_it_arrives(
        owners: Path, other: Path, later: bool) -> None:
    if later:
        land(owners)
        git(other, "pull", "-q")
        assert state(other, "SR-001")[0] == "confirmed"
    assert tidy.run("undo", ["SR-001", "--root", str(owners)]) == 0
    save(owners, "revocation")
    land(owners)
    git(other, "pull", "-q")
    assert state(other, "SR-001")[0] == state(owners, "SR-001")[0] == "proposed"


def push(root: Path, monkeypatch: pytest.MonkeyPatch, branch: str, was: str,
         address: bool = True, commit: str = "") -> int:
    """The push check for HEAD onto the shared ``branch``, which the remote has at ``was``; with
    ``commit``, for that one by its hash."""
    tip = commit or git(root, "rev-parse", "HEAD").strip()
    monkeypatch.setattr(sys, "stdin", io.StringIO(
        f"{commit or 'refs/heads/work'} {tip} refs/heads/{branch} {was}\n"))
    to = ["--push-url", str(root.parent / "shared.git")] if address else []
    return cli.main(["merge-check", "--hook", "pre-push", "--no-run", "--root", str(root), *to])


def forge(root: Path, monkeypatch: pytest.MonkeyPatch,
          answer: str = "sha256:" + "0" * 64, by: str = "auto-model") -> str:
    """An approval in the judge's name that a script wrote, saved on the branch; its name."""
    monkeypatch.setattr(log, "_validate_append", lambda *_: None)
    core = open_core(root)
    forged = core.log_append("events", "approval", {
        "records": approval_items(core, ["INT-001"]), "by": by, "job": "judge-1",
        "prompt_digest": "sha256:x", **({"answers": [answer]} if answer else {}),
        "auto": {"model": "haiku", "confidence": 0.9, "clear": True}})
    save(root, "approval")
    return forged.name


@pytest.mark.sr("SR-710")
def test_a_judge_approval_nothing_here_shows_is_held_before_shared_main(
        owners: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = git(owners, "rev-parse", "origin/main").strip()
    assert premerge.owner_holds(owners, base) == []         # the judge gave this one
    forged = forge(owners, monkeypatch)
    assert state(owners, "INT-001")[0] == "proposed"
    [line] = premerge.owner_holds(owners, base)
    assert forged in line and "take it out" in line
    git(owners, "push", "-q", "--no-verify", "origin", "HEAD:main")
    assert premerge.owner_holds(owners, base) == []         # a colleague's, landed: no hold


@pytest.mark.sr("SR-710")
@pytest.mark.parametrize("moved", [False, True])
def test_a_push_asks_the_remote_not_this_copys_own_picture_of_it(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys, moved: bool) -> None:
    """One git command moves ``refs/remotes/origin/main``: it vouches for nothing at a push."""
    was = git(owners, "rev-parse", "origin/main").strip()

    push(owners, monkeypatch, "main", was)
    assert "says iaso's judge gave it" not in capsys.readouterr().out
    forged = forge(owners, monkeypatch)
    if moved:
        git(owners, "update-ref", "refs/remotes/origin/main", "HEAD")
        assert state(owners, "INT-001")[0] == "confirmed"   # a reader trusts it, the push does not
    assert push(owners, monkeypatch, "main", was) == 1
    assert forged in capsys.readouterr().out


@pytest.mark.sr("SR-710")
def test_a_real_one_on_shared_main_holds_no_push_from_a_copy_without_the_answer(
        owners: Path, other: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """The remote itself vouches for it, even where this copy's picture of it is gone."""
    before = git(owners, "rev-parse", "origin/main").strip()
    git(owners, "push", "-q", "--no-verify", "origin", f"{before}:refs/heads/old")
    [entry] = (owners / ".iaso/log/approval").glob("*.json")
    push(other, monkeypatch, "old", before)
    assert entry.name in capsys.readouterr().out            # not on shared main yet
    land(owners)
    git(other, "update-ref", "-d", "refs/remotes/origin/main")
    push(other, monkeypatch, "old", before)
    assert entry.name not in capsys.readouterr().out


@pytest.mark.sr("SR-710")
def test_an_answer_made_up_beside_it_vouches_for_nothing_at_a_push(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """Whoever writes the approval's file can write the answer's too, dated as they like."""
    was = git(owners, "rev-parse", "origin/main").strip()
    forged = forge(owners, monkeypatch, owner_answers(owners, ["INT-001"]))
    assert state(owners, "INT-001")[0] == "confirmed"       # it passes for real here
    assert push(owners, monkeypatch, "main", was) == 1
    assert forged in capsys.readouterr().out


@pytest.mark.sr("SR-710")
@pytest.mark.parametrize("by", ["auto-model", "owner"])
def test_a_push_that_does_not_say_where_it_goes_is_held_only_for_an_unproven_approval(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys, by: str) -> None:
    """A hook of the owner's own that calls iaso without the address. git still tells it what the
    shared main holds, so this copy's picture of it, which can be moved, is not needed there."""
    was = git(owners, "rev-parse", "origin/main").strip()
    push(owners, monkeypatch, "main", was, address=False)
    said = capsys.readouterr().out
    assert "approval entry" not in said and "--push-url" not in said
    forged = forge(owners, monkeypatch, by=by)
    git(owners, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert push(owners, monkeypatch, "main", was, address=False) == 1
    said = capsys.readouterr().out
    assert forged in said and '--push-url "$2"' in said


@pytest.mark.sr("SR-710")
@pytest.mark.parametrize("address", [True, False])
def test_where_the_check_only_warns_the_push_goes_on_and_names_the_approval(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys, address: bool) -> None:
    """The warning went to a list that no push prints, so nobody saw it."""
    was = git(owners, "rev-parse", "origin/main").strip()
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("merge.owner-words: warn\n", encoding="utf-8")
    push(owners, monkeypatch, "main", was, address)
    assert "only a hint" not in capsys.readouterr().out
    forged = forge(owners, monkeypatch)
    assert push(owners, monkeypatch, "main", was, address) == 0
    said = capsys.readouterr().out
    assert forged in said and "only a hint, the push goes on" in said
    assert ("--push-url" in said) != address


@pytest.mark.sr("SR-710")
def test_the_commit_that_is_pushed_is_read_not_the_one_checked_out(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    was = git(owners, "rev-parse", "origin/main").strip()
    clean = git(owners, "rev-parse", "HEAD").strip()
    forged = forge(owners, monkeypatch)
    made_up = git(owners, "rev-parse", "HEAD").strip()
    push(owners, monkeypatch, "main", was, commit=clean)
    assert forged not in capsys.readouterr().out
    git(owners, "reset", "-q", "--hard", clean)
    assert push(owners, monkeypatch, "main", was, commit=made_up) == 1
    assert forged in capsys.readouterr().out


@pytest.mark.sr("SR-710")
def test_a_new_branch_is_not_held_for_what_shared_main_has_where_the_hook_names_no_remote(
        owners: Path, other: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    """One copy here would have named 407 old entries, nearly all real, at each new branch."""
    land(owners)
    git(other, "fetch", "-q")
    git(other, "config", "user.name", "T")
    git(other, "config", "user.email", "t@example.com")
    push(other, monkeypatch, "new", "0" * 40, address=False)
    assert "approval entry" not in capsys.readouterr().out
    forged = forge(other, monkeypatch)
    assert push(other, monkeypatch, "new", "0" * 40, address=False) == 1
    assert forged in capsys.readouterr().out


@pytest.mark.sr("SR-710")
def test_the_answer_is_found_in_a_work_copy_however_many_were_used_since(
        owners: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With over a hundred work copies, 26 real approvals failed on the owner's own machine: only
    the sixteen copies used last were read."""
    old, new = tmp_path / "old", tmp_path / "new"
    for copy in (old, new):
        git(owners, "worktree", "add", "-q", "-b", copy.name, str(copy))
    said = owner_answers(old, ["INT-001"])
    owner_answers(new, ["SR-001"], "Every page")
    monkeypatch.setattr(log, "SIBLING_MAX", 1)
    forge(owners, monkeypatch, said)
    assert state(owners, "INT-001")[0] == "confirmed"


@pytest.mark.sr("SR-710")
@pytest.mark.parametrize("by", ["auto-judge", "auto-model"])
def test_a_judge_approval_that_cites_no_answer_needs_its_receipt_too(
        owners: Path, monkeypatch: pytest.MonkeyPatch, capsys, by: str) -> None:
    """One can rest on the request's own words, and the verdict or the message it cites can be
    committed beside it by force."""
    was = git(owners, "rev-parse", "origin/main").strip()
    forged = forge(owners, monkeypatch, "", by)
    assert push(owners, monkeypatch, "main", was) == 1
    assert forged in capsys.readouterr().out
    assert forged in "".join(premerge.owner_entries(owners, was))
