"""SR-567 EX-2: while the intent loop explores, two questions never share one call. Live runs
batched them although the skill says one per call, so the hook refuses it."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from iaso.hosts.claude_code import ask_gate, pretool, question_answer
from iaso.understand import cmd_intent, files, judge

pytestmark = pytest.mark.sr("SR-567")
DIGEST = "sha256:" + "a" * 64


def _ask(repo: Path, count: int, tool: str = "AskUserQuestion") -> str:
    options = [{"label": "Yes", "description": "It does."}, {"label": "No", "description": "Not."}]
    asked = {"questions": [{"question": f"Part {n}?", "options": options} for n in range(count)]}
    return str(pretool.decide(str(repo), "s1", tool, asked))


@pytest.mark.parametrize("tool", ask_gate.QUESTION_TOOLS)
def test_two_exploring_questions_never_share_a_call(repo: Path, tool: str) -> None:
    assert "one per call" not in _ask(repo, 2, tool)      # no loop: an ordinary question
    cmd_intent.open_loop(repo, "s1", DIGEST)
    assert "one per call" in _ask(repo, 2, tool)
    assert "one per call" not in _ask(repo, 1, tool)


def test_the_judges_questions_still_come_all_at_once(repo: Path) -> None:
    path = cmd_intent.open_loop(repo, "s1", DIGEST)
    files.write_json_atomic(judge.questions_path(repo, "s1"),
                            [{"question": "Which one?", "options": []}])
    assert "one per call" not in _ask(repo, 2)
    judge.questions_path(repo, "s1").unlink()
    data = files.read_json(path)
    cmd_intent.save(path, {**data, "intent": "INT-001"})   # a gate has run
    assert "one per call" not in _ask(repo, 2)


@pytest.mark.parametrize("said, ends", [("go", True), ("Go.", True), ("/iaso go", True),
                                         ("go with the first one", False), ("Me", False)])
def test_go_as_an_answer_ends_the_exploring_questions(
        repo: Path, hook_input, said: str, ends: bool) -> None:
    """vm-run.1WBm: answered go, the agent asked the same question four times and got stuck."""
    asked = {"questions": [{"question": "Who is it for?", "header": "Who", "multiSelect": False,
                            "options": [{"label": "Me", "description": ""}]}]}

    def told() -> str:
        out = io.StringIO()
        payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                             tool_response={**asked, "answers": {"Who is it for?": said}})
        assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
        return out.getvalue()

    assert "ends the exploring" not in told()      # no loop: an ordinary answer
    session = json.loads(hook_input("PostToolUse"))["session_id"]
    path = cmd_intent.open_loop(repo, session, DIGEST)
    assert ("ends the exploring" in told()) is ends
    cmd_intent.save(path, {**files.read_json(path), "intent": "INT-001"})
    assert "ends the exploring" not in told()      # past exploring: the gates own what is next


@pytest.mark.sr("SR-630")
def test_a_new_loop_is_told_to_ask_about_the_problem_first(repo: Path) -> None:
    """A live run went straight to the records: the ready line said nothing needs asking."""
    from iaso.understand import cmd_clarify
    from iaso.understand.cmd_clarify import Outcome

    path = cmd_intent.open_loop(repo, "s1", DIGEST)

    def told() -> str:
        ready = Outcome(state="ready", digest=DIGEST, lines=[cmd_clarify.READY])
        return " ".join(cmd_intent.ready_in_loop(repo, "s1", ready).lines)

    first = told()
    for topic in ("who it is for", "situation", "hurts", "success", "out of scope"):
        assert topic in first
    assert "Nothing in your request needs asking" not in first
    cmd_intent.save(path, {**files.read_json(path), "intent": "INT-001"})
    assert "who it is for" not in told()      # its records are written: on to the gate


@pytest.mark.sr("SR-630")
def test_the_problem_comes_before_the_checks_own_questions(repo: Path) -> None:
    """The evaluator, 2026-12-30: on a vague request the check asks how it will be reached, and
    the agent asked that first."""
    from iaso import levels
    from iaso.understand.cmd_clarify import ASK_QUESTIONS, Outcome

    path = cmd_intent.open_loop(repo, "s1", DIGEST)
    asks = Outcome("ask", DIGEST, [ASK_QUESTIONS.format(n=1)], [{"question": "Web or terminal?"}])

    def told() -> list[str]:
        out = cmd_intent.ready_in_loop(repo, "s1", asks)
        assert out.questions == asks.questions and out.lines[-1] == asks.lines[0]
        return out.lines[:-1]

    first, = told()
    for topic in ("who it is for", "situation", "hurts", "success", "out of scope"):
        assert topic in first
    levels.machine_file().parent.mkdir(parents=True, exist_ok=True)
    levels.machine_file().write_text("ask.problem: warn\n", encoding="utf-8")
    assert told() == []         # there the owner is not asked
    levels.machine_file().unlink()
    cmd_intent.save(path, {**files.read_json(path), "intent": "INT-001"})
    assert told() == []         # its records are written: the check's questions alone
