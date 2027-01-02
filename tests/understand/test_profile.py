"""The one question a loop opens with: how strictly iaso checks it (``understand.profile``)."""

from __future__ import annotations

import argparse
import io
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from core.test_levels import clean, machine  # noqa: F401

from iaso import levels
from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.understand import cmd_intent, files, profile, worker
from understand.test_intent_loop import NO_GAP, SESSION, WORDS, _run, _say

pytestmark = pytest.mark.sr("SR-709")


@pytest.fixture
def opened(repo: Path, engine_standins: Any, monkeypatch: pytest.MonkeyPatch,
           capsys: pytest.CaptureFixture[str]) -> tuple[Path, Path, dict]:
    """A loop just opened with its owner there: (the checkout, its state file, the question)."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    digest = _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)       # the words are read as soon as they are typed
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--profile", "landing", "--why", "Opus builds it",
                "--models", "claude-opus-5-6") == 0
    asked = json.loads(capsys.readouterr().out.splitlines()[0])
    return repo, cmd_intent.loop_path(repo, SESSION, digest), asked


def _answer(root: Path, hook_input: Any, asked: dict, label: str) -> str:
    out = io.StringIO()
    text = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", session_id=SESSION, tool_name="AskUserQuestion",
                         tool_input=asked, tool_response={"answers": {text: label}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=root) == 0
    levels.forget()
    return out.getvalue()


def test_the_loop_asks_once_with_the_recommended_one_first(
        opened: tuple, capsys: pytest.CaptureFixture[str]) -> None:
    from iaso.hosts.claude_code.pretool import incomplete_question

    repo, _path, asked = opened
    (question,) = asked["questions"]
    assert WORDS[:40] in question["question"]
    assert [o["label"] for o in question["options"]] == [
        "Stop only at the merge (Recommended)", "Every check stops", "Hints only",
        "Quick questions and stop at the merge"]
    assert "Recommended: Opus builds it." in question["options"][0]["description"]
    assert incomplete_question(asked) == ""
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0      # answered or not
    out = capsys.readouterr().out
    assert "How strictly" not in out and "intent loop open" in out


@pytest.mark.sr("SR-630")
def test_quick_questions_are_asked_once_and_then_only_the_merge_stops(
        opened: tuple, hook_input: Any, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str]) -> None:
    from iaso.hosts.claude_code import pretool
    from iaso.understand import cmd_clarify

    repo, path, asked = opened
    option = {"label": "Yes", "description": "It does."}
    two = {"questions": [{"question": q, "options": [option, {**option, "label": "No"}]}
                         for q in ("Who is it for?", "What hurts?")]}
    ready = cmd_clarify.Outcome("ready", files.read_json(path)["digest"], [cmd_clarify.READY])
    for label, told, notice in (
            ("Quick questions and stop at the merge", "in ONE question-tool call", "Beside the"),
            ("Stop only at the merge", "The owner is not asked", "Otherwise ask nothing")):
        _answer(repo, hook_input, asked, label)
        monkeypatch.setattr(levels, "LOOP_SESSION", SESSION)
        got = " ".join(cmd_intent.ready_in_loop(repo, SESSION, ready).lines)
        assert told in got and "one question per call" not in got
        assert notice in levels.notice(repo)
        capsys.readouterr()
        assert cmd_intent.cmd_status(open_core(repo), argparse.Namespace(
            session=SESSION, as_json=False)) == 0
        assert told in capsys.readouterr().out      # an agent that goes on with the loop hears it
        denied = str(pretool.decide(str(repo), SESSION, "AskUserQuestion", two))
        assert "one per call" not in denied
        assert levels.stop("gate.sketch", "no sketch", repo) == ""
        assert profile.PROFILES[files.read_json(path)["levels"]["preset"]][0] == label
    assert levels.PRESETS["clarify"]["merge.*"] == levels.BLOCK


def test_nobody_there_means_no_question(
        repo: Path, engine_standins: Any, capsys: pytest.CaptureFixture[str]) -> None:
    engine_standins.dispatcher.script = {"clarify": NO_GAP}
    _say(repo, "/iaso intent " + WORDS)
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0
    assert "How strictly" not in capsys.readouterr().out


def test_the_answer_sets_the_loop_and_reaches_its_own_merge_alone(
        opened: tuple, hook_input: Any, tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch) -> None:
    repo, path, asked = opened
    machine("preset: trial")
    assert "Stop only at the merge" in _answer(
        repo, hook_input, asked, "Stop only at the merge (Recommended)")
    assert files.read_json(path)["levels"]["preset"] == "landing"
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "intent/x", str(copy))
    assert _run(copy, "adopt") == 0
    monkeypatch.setattr(levels, "SESSION", SESSION)
    assert levels.level("guard.stage", copy) == "warn"
    assert levels.level("merge.tests", copy) == "block"     # harder than this machine's
    levels.forget()
    assert levels.level("merge.tests", repo) == "warn"      # main follows the machine
    levels.forget()
    levels.MERGING = "intent/x"
    assert levels.level("merge.tests", repo) == "block"     # but not for that branch's merge
    assert levels.level("merge.owner-words", repo) == "warn"        # the machine's own


def test_only_a_logged_answer_softens_a_merge(
        opened: tuple, hook_input: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, path, asked = opened
    monkeypatch.setattr(levels, "SESSION", SESSION)
    git(repo, "checkout", "-q", "-b", "intent/x")
    git(repo, "config", "branch.intent/x.iasoloop", profile._id(files.read_json(path)))
    levels.set_loop(repo, ["trial"])                        # the agent's own choice
    assert levels.level("merge.tests", repo) == "block"
    levels.forget()
    _answer(repo, hook_input, asked, "Hints only")
    assert levels.level("merge.tests", repo) == "warn"
    assert levels.level("merge.owner-words", repo) == "block"
    # a loop that sets other checks alone, or is over, leaves the pick as it is here too
    files.write_json_atomic(path, {**files.read_json(path), "levels": {"guard.stage": "block"}})
    assert levels.level("merge.tests", repo) == "warn"
    files.write_json_atomic(path, {**files.read_json(path), "levels": {"merge.tests": "block"}})
    assert levels.level("merge.tests", repo) == "block"     # the harder one it set itself
    path.unlink()
    assert levels.level("merge.tests", repo) == "warn"


@pytest.fixture
def bound(opened: tuple, hook_input: Any, tmp_path: Path,
          monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    """The owner picked hints only, and the loop went on in a work copy on intent/x."""
    repo, path, asked = opened
    _answer(repo, hook_input, asked, "Hints only")
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "intent/x", str(copy))
    assert _run(copy, "adopt") == 0
    monkeypatch.setattr(levels, "SESSION", SESSION)
    assert _at(copy) == "warn"
    return repo, copy, path


def _at(root: Path, branch: str = "") -> str:
    levels.forget()
    with levels.merging(branch):
        return levels.level("merge.tests", root)


def _second(copy: Path, engine: Any, capsys: pytest.CaptureFixture[str]) -> dict | None:
    """A second loop in the same work copy, and the question it asked."""
    engine.dispatcher.script = {"clarify": NO_GAP}
    _say(copy, "/iaso intent add divide next to subtract")
    worker.run_once(open_core(copy), SESSION)
    capsys.readouterr()
    assert _run(copy, "open", "--wait", "--timeout", "5") == 0
    first = capsys.readouterr().out.splitlines()[0]
    return json.loads(first) if first.startswith("{") else None


@pytest.mark.parametrize("attended", ["1", ""])
def test_a_pick_reaches_no_later_loop_on_the_branch(
        bound: tuple, engine_standins: Any, monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str], attended: str) -> None:
    repo, copy, _ = bound
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", attended)
    assert bool(_second(copy, engine_standins, capsys)) == bool(attended)
    assert _at(repo, "intent/x") == "block"


def test_the_strictest_of_a_branchs_picks_counts(
        opened: tuple, hook_input: Any, tmp_path: Path, engine_standins: Any,
        capsys: pytest.CaptureFixture[str]) -> None:
    repo, _path, asked = opened
    machine("preset: trial")
    _answer(repo, hook_input, asked, "Every check stops")
    copy = tmp_path / "copy"
    git(repo, "worktree", "add", "-q", "-b", "intent/x", str(copy))
    assert _run(copy, "adopt") == 0
    _answer(copy, hook_input, _second(copy, engine_standins, capsys), "Hints only")
    assert _at(repo, "intent/x") == "block" and _at(repo, "main") == "warn"


def test_a_pick_is_over_at_the_landing_and_follows_a_rename(bound: tuple) -> None:
    from iaso import stages

    repo, copy, _ = bound
    git(copy, "branch", "-m", "intent/x", "intent/y")
    assert _at(repo, "intent/y") == "warn" and _at(repo, "intent/x") == "block"
    stages.close(copy)
    assert _at(repo, "intent/y") == "block"


@pytest.mark.parametrize("extra", [
    (), ("--models", "claude-opus-5-6"), ("--levels", "trial")])
def test_opening_again_keeps_the_owners_pick(
        opened: tuple, hook_input: Any, capsys: pytest.CaptureFixture[str],
        extra: tuple) -> None:
    repo, path, asked = opened
    _answer(repo, hook_input, asked, "Every check stops")
    worker.run_once(open_core(repo), SESSION)
    capsys.readouterr()
    assert _run(repo, "open", "--wait", "--timeout", "5", *extra) == 0
    assert files.read_json(path)["levels"] == {"preset": "full", "models": "claude-opus-5-6"}
    assert ("the owner picked" in capsys.readouterr().out) == ("--levels" in extra)
    assert _run(repo, "open", "--wait", "--ask-again") == 0
    _answer(repo, hook_input, json.loads(capsys.readouterr().out.splitlines()[0]), "Hints only")
    assert files.read_json(path)["levels"]["preset"] == "trial"


def test_a_push_follows_each_branchs_own_pick(
        bound: tuple, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from iaso.boundary import cli, prepush

    _repo, copy, _ = bound
    seen: list[str] = []

    def report(core: Any, *_a: object, **_k: object) -> SimpleNamespace:
        seen.append(levels.level("merge.tests", core.root))
        return SimpleNamespace(full_run={}, exit=0)

    monkeypatch.setattr(cli, "_print_report", report)
    tip = subprocess.run(["git", "rev-parse", "HEAD"], cwd=copy, capture_output=True, text=True,
                         check=True).stdout.strip()
    pushed = {"refs/heads/main": "one", "refs/heads/intent/x": "two", "HEAD": "three"}
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(
        f"{ref} {tip} refs/heads/{base} {tip}\n" for ref, base in pushed.items())))
    monkeypatch.setattr(prepush, "hook_bases", lambda _root, lines, _base: [
        (ref := lines[0].split()[0], pushed[ref])])
    assert cli._check_push(open_core(copy), True) == 0
    assert seen == ["block", "warn", "warn"]


def test_another_answer_picks_nothing(opened: tuple, hook_input: Any) -> None:
    repo, path, asked = opened
    said = _answer(repo, hook_input, asked, "whatever you like")
    assert "preset" not in files.read_json(path)["levels"] and "Hints only" not in said


def test_every_profile_is_a_preset() -> None:
    assert set(profile.PROFILES) <= set(levels.PRESETS)
