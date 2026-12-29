"""The one question a loop opens with: how strictly iaso checks it (``understand.profile``)."""

from __future__ import annotations

import io
import json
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
        "Stop only at the merge (Recommended)", "Hints only", "Every check stops"]
    assert "Recommended: Opus builds it." in question["options"][0]["description"]
    assert incomplete_question(asked) == ""
    worker.run_once(open_core(repo), SESSION)
    assert _run(repo, "open", "--wait", "--timeout", "5") == 0      # answered or not
    out = capsys.readouterr().out
    assert "How strictly" not in out and "intent loop open" in out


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
    git(repo, "config", "branch.intent/x.iasoloop", files.read_json(path)["digest"])
    levels.set_loop(repo, ["trial"])                        # the agent's own choice
    assert levels.level("merge.tests", repo) == "block"
    levels.forget()
    _answer(repo, hook_input, asked, "Hints only")
    assert levels.level("merge.tests", repo) == "warn"
    assert levels.level("merge.owner-words", repo) == "block"


def test_another_answer_picks_nothing(opened: tuple, hook_input: Any) -> None:
    repo, path, asked = opened
    said = _answer(repo, hook_input, asked, "whatever you like")
    assert "levels" not in files.read_json(path) and "Hints only" not in said


def test_every_profile_is_a_preset() -> None:
    assert set(profile.PROFILES) <= set(levels.PRESETS)
