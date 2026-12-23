"""SR-156: the owner's answers to the question tool are logged, and change no record."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer

pytestmark = pytest.mark.sr("SR-212")

ASKED = {"questions": [{"question": "Run the slow tests now or later?", "header": "Tests",
                        "options": [{"label": "now", "description": ""},
                                    {"label": "later", "description": ""}],
                        "multiSelect": False}]}


def _answers(repo: Path) -> list:
    return [e for e in open_core(repo).log_read("events", ["question-answer"])]


def _run(repo: Path, hook_input, response: object) -> str:
    out = io.StringIO()
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=ASKED,
                         tool_response=response)
    assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    return out.getvalue()


def test_logs_question_options_and_answer(repo: Path, hook_input) -> None:  # EX-1
    out = _run(repo, hook_input, {"questions": ASKED["questions"],
                                  "answers": {"Run the slow tests now or later?": "later"}})
    assert out == ""
    (entry,) = _answers(repo)
    assert entry.payload["session"] == "test-session"
    assert entry.payload["question"] == "Run the slow tests now or later?"
    assert entry.payload["options"] == [{"label": "now", "description": ""},
                                        {"label": "later", "description": ""}]
    assert entry.payload["answer"] == "later" and entry.payload["via"] == "question-tool"
    assert entry.payload["question_id"]


def test_an_answer_that_says_confirm_confirms_nothing(repo: Path, hook_input) -> None:  # EX-2
    _run(repo, hook_input, {"answers": {"Run the slow tests now or later?":
                                        "yes, confirm SR-005"}})
    assert [e.kind for e in open_core(repo).log_read("events")] == ["question-answer"]


@pytest.mark.parametrize("response", [{"answers": {}}, {}, "dismissed", None])
def test_a_dismissed_question_logs_nothing(repo: Path, hook_input,
                                           response: object) -> None:  # EX-3
    assert _run(repo, hook_input, response) == ""
    assert _answers(repo) == []


@pytest.mark.sr("SR-210")
def test_a_stand_in_call_outside_the_stand_in_session_logs_nothing(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    """report-d39d9c87: in a real session (no stand-in marker) a tool under the stand-in's name
    is not iaso's: an agent's own server could answer for the owner, so nothing is logged."""
    from iaso.hosts.claude_code import ask_gate

    monkeypatch.delenv(ask_gate.STAND_IN_ENV, raising=False)
    data = {"questions": ASKED["questions"],
            "answers": {"Run the slow tests now or later?": "now"}}
    out = io.StringIO()
    for response in ({"structuredContent": data, "content": []},
                     [{"type": "text", "text": json.dumps(data)}], data):
        payload = hook_input("PostToolUse", tool_name=ask_gate.STAND_IN_TOOL, tool_input=ASKED,
                             tool_response=response)
        assert question_answer.main(stdin=io.StringIO(payload), stdout=out, root=repo) == 0
    assert out.getvalue() == ""
    assert list(open_core(repo).log_read("events")) == []


def test_a_stand_in_call_is_logged_like_an_askuserquestion_call(
        repo: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    """DEC-407: the stand-in's MCP result (structuredContent, or JSON in a text block) is read
    as AskUserQuestion's response, in the evaluator's stand-in session."""
    from iaso.hosts.claude_code import ask_gate

    monkeypatch.setenv(ask_gate.STAND_IN_ENV, "1")
    data = {"questions": ASKED["questions"],
            "answers": {"Run the slow tests now or later?": "now"}}
    for response in ({"structuredContent": data, "content": []},
                     [{"type": "text", "text": "User has answered your questions"},
                      {"type": "text", "text": json.dumps(data)}]):
        payload = hook_input("PostToolUse", tool_name=ask_gate.STAND_IN_TOOL, tool_input=ASKED,
                             tool_response=response)
        assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                    root=repo) == 0
    first, second = _answers(repo)
    assert first.payload == second.payload
    assert first.payload["answer"] == "now" and first.payload["via"] == "question-tool"


def test_an_answer_in_main_reaches_a_worktrees_judge_question(
        repo: Path, hook_input, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """report-955ebdc4: a judge question raised in a worktree, which the agent put in its own
    words there (``iaso question reword``), is answered by the owner's question-tool answer
    given in a session whose hook root is the main checkout."""
    import subprocess

    from iaso.understand import files, judge

    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-b", "side", str(wt)], cwd=repo, check=True,
                   capture_output=True)
    raised = "Should SR-001 hold the slow tests back until the fast ones pass?"
    files.write_json_atomic(judge.questions_path(wt, "test-session"), [{
        "key": judge.question_key(raised), "question": raised, "job": "j",
        "options": [{"label": "now"}, {"label": "later"}],
        "records": [{"id": "SR-001", "hash": "h"}]}])
    from iaso.understand import rewordcheck

    worded = ASKED["questions"][0]
    monkeypatch.setattr(rewordcheck, "check_now", lambda core, job: True)   # same meaning
    judge.reword(open_core(wt), "test-session", [judge.question_key(raised)],
                 worded["question"], worded["header"], worded["options"])
    assert judge.unanswered(open_core(wt), "test-session") != []
    _run(repo, hook_input, {"answers": {worded["question"]: "later"}})
    (entry,) = _answers(repo)
    assert entry.payload["asked"]["key"] == judge.question_key(raised)
    assert judge.unanswered(open_core(wt), "test-session") == []


@pytest.mark.sr("SR-210")
def test_the_stand_in_is_a_question_tool_only_in_the_stand_in_session(
        monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.hosts.claude_code import ask_gate

    monkeypatch.delenv(ask_gate.STAND_IN_ENV, raising=False)
    assert ask_gate.question_tools() == ("AskUserQuestion",)
    monkeypatch.setenv(ask_gate.STAND_IN_ENV, "1")
    assert ask_gate.STAND_IN_TOOL in ask_gate.question_tools()


@pytest.mark.sr("SR-210")
def test_a_call_of_any_other_tool_logs_nothing(repo: Path, hook_input) -> None:
    """report-d39d9c87: a hook matcher pointing another tool here never speaks for the owner."""
    data = {"questions": ASKED["questions"],
            "answers": {"Run the slow tests now or later?": "now"}}
    payload = hook_input("PostToolUse", tool_name="mcp__x__ask", tool_input=ASKED,
                         tool_response=data)
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=repo) == 0
    assert list(open_core(repo).log_read("events")) == []


@pytest.mark.sr("SR-611")
def test_claude_preserves_an_ambiguous_reply_once(repo: Path, hook_input) -> None:
    question = "Can this ship?"
    questions = [
        {"id": key, "question": question, "options": [{"label": label, "description": ""}]}
        for key, label in (("a", "Ship A"), ("b", "Ship B"))
    ]
    wire = hook_input("PostToolUse", tool_name="AskUserQuestion",
                      tool_input={"questions": questions},
                      tool_response={"answers": {question: "Ship B"}})
    assert question_answer.main(stdin=io.StringIO(wire), stdout=io.StringIO(), root=repo) == 0
    (entry,) = _answers(repo)
    assert entry.payload["answer"] == "Ship B"
    assert entry.payload["unassigned"] is True
    assert {shown["id"] for shown in entry.payload["presentations"]} == {"a", "b"}
    assert "asked" not in entry.payload


@pytest.mark.sr("SR-611")
def test_claude_requests_separate_calls_before_identical_wording_can_collapse(repo: Path) -> None:
    from iaso.hosts.claude_code import pretool

    option = {"label": "Apply", "description": "Apply the setting"}
    questions = [{"id": key, "question": "Apply this setting?", "options": [option]}
                 for key in ("a", "b")]
    decision = pretool.decide(repo, "test-session", "AskUserQuestion", {"questions": questions})
    assert decision["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "separate calls" in decision["hookSpecificOutput"]["permissionDecisionReason"]
