"""The owner drops an open intent loop they no longer want, so no new session reopens it."""

from __future__ import annotations

from pathlib import Path

import pytest

from iaso.understand import cmd_intent, gate

pytestmark = pytest.mark.sr("SR-447")

OLD, NEW = "sa", "sb"
DIGEST = "sha256:" + "b" * 64


def _drop(repo: Path, *argv: str) -> int:
    return cmd_intent.run("intent", ["drop", *argv, "--root", str(repo), "--session", NEW])


def test_drop_removes_every_copy_and_lets_the_session_go(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    old = cmd_intent.open_loop(repo, OLD, DIGEST)
    gate.close(repo, OLD, DIGEST, "your request is being checked")
    assert cmd_intent.run("intent", ["adopt", "--root", str(repo), "--session", NEW]) == 0
    gate.close(repo, OLD, DIGEST, "your request is being checked")  # the drop opens it too
    gate.close(repo, NEW, DIGEST, "your request is being checked")
    assert _drop(repo, "--digest", "b" * 12) == 0
    assert "dropped" in capsys.readouterr().out
    assert not old.exists() and not cmd_intent.loop_path(repo, NEW, DIGEST).exists()
    assert not gate.is_closed(repo, OLD) and not gate.is_closed(repo, NEW)


def test_drop_never_guesses_between_two_loops(repo: Path, capsys: pytest.CaptureFixture) -> None:
    one = cmd_intent.open_loop(repo, OLD, DIGEST)
    two = cmd_intent.open_loop(repo, "sc", "sha256:" + "c" * 64)
    assert _drop(repo) == 1
    assert "nothing dropped" in capsys.readouterr().err
    assert one.exists() and two.exists()
    assert _drop(repo, "--from-session", "sc") == 0
    assert one.exists() and not two.exists()


def _started(repo: Path) -> None:
    """A loop open on a started idea."""
    from iaso import ideas

    ideas.add(repo, "colour the totals", why="w")
    path = cmd_intent.open_loop(repo, OLD, DIGEST)
    cmd_intent.save(path, {**dict(cmd_intent.loops(repo)[0][1]),
                           "idea": {"id": "I-1", "text": "colour the totals", "by": "agent"}})
    with ideas.change(repo) as rows:
        rows[0].update(state="started", started={"session": OLD})


@pytest.mark.sr("SR-649")
def test_649_ex6_dropping_a_loop_asks_what_to_do_with_its_idea(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    from iaso import ideas

    _started(repo)
    assert _drop(repo) == 0
    out = capsys.readouterr().out
    assert "colour the totals" in out and "Back on the list" in out and "Close it" in out
    [idea] = ideas.load(repo)
    assert idea["state"] == "open" and "started" not in idea


@pytest.mark.sr("SR-649")
def test_649_ex7_answered_close_leaves_the_list_and_keeps_the_reason(
        repo: Path, capsys: pytest.CaptureFixture) -> None:
    from iaso import ideas
    from understand.ideas_help import pick, run

    _started(repo)
    _drop(repo)
    assert run(repo, "answer", "I-1") != 0 and ideas.load(repo)[0]["state"] == "open"
    pick(repo, "I-1", "dropped", "Close it")
    assert run(repo, "answer", "I-1") == 0
    capsys.readouterr()
    run(repo)
    assert "colour the totals" not in capsys.readouterr().out
    run(repo, "--closed")
    out = capsys.readouterr().out
    assert "colour the totals" in out and "gave up its loop" in out
