"""report-480d900f: a merge conflict answered through the question tool is applied."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from mergedriver.mdhelpers import THEIRS_STATEMENT, conflicted, events, parse

from iaso.api import open_core
from iaso.hosts.claude_code import question_answer
from iaso.mergedriver import conflicts

pytestmark = pytest.mark.sr("SR-212")
SR = ".iaso/requirements/SR-005.md"


def _ask(repo: Path, hook_input, question: str, answer: str) -> None:
    asked = {"questions": [{"question": question, "header": "Conflict", "multiSelect": False,
                            "options": [{"label": "main's", "description": ""},
                                        {"label": "feat-x's", "description": ""}]}]}
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={"questions": asked["questions"],
                                        "answers": {question: answer}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=repo) == 0


def test_a_conflict_answered_through_the_question_tool_is_applied(repo: Path,
                                                                  hook_input) -> None:
    ic = conflicted(repo)
    asked = {"questions": conflicts.ask(open_core(repo), ic, "s")["questions"]}
    question = asked["questions"][0]["question"]
    payload = hook_input("PostToolUse", tool_name="AskUserQuestion", tool_input=asked,
                         tool_response={**asked,
                                        "answers": {question: "Keep feat-x's version"}})
    assert question_answer.main(stdin=io.StringIO(payload), stdout=io.StringIO(),
                                root=repo) == 0
    assert not conflicts.open_conflicts(open_core(repo))
    assert parse((repo / SR).read_text(encoding="utf-8"))[0]["statement"] == THEIRS_STATEMENT
    (entry,) = events(repo, "conflict-resolution")
    assert entry["take"] == "theirs"


def test_an_unrelated_question_leaves_the_conflict_open(repo: Path, hook_input) -> None:
    conflicted(repo)
    _ask(repo, hook_input, "Run the slow tests now?", "feat-x's")
    assert len(conflicts.open_conflicts(open_core(repo))) == 1


@pytest.mark.sr("SR-744")
@pytest.mark.parametrize("how", ["another question", "a preview", "an option that lies"])
def test_attempt_a_hand_written_question_file_settles_no_conflict(
        repo: Path, hook_input, how: str) -> None:
    """The file says what to ask; the owner must have read both versions in iaso's words."""
    from iaso.understand.judge import question_key

    ic = conflicted(repo)
    asked = {"questions": conflicts.ask(open_core(repo), ic, "s")["questions"]}
    [q] = asked["questions"]
    if how == "another question":
        q["question"] = "Shall I tidy the notes?"
    elif how == "an option that lies":
        q["options"][1]["description"] = "Keeps main's version as it is."
    else:
        q["options"][0]["preview"] = "Only the tests are run again."
    [path] = (repo / ".iaso/session").glob(f"*/{conflicts.QUESTIONS_FILE}")
    filed = json.loads(path.read_text("utf-8"))
    filed[0].update(key=question_key(q["question"]), shown=conflicts.shown_as(q))
    path.write_text(json.dumps(filed), encoding="utf-8")
    out = io.StringIO()
    question_answer.main(stdin=io.StringIO(hook_input(
        "PostToolUse", tool_name="AskUserQuestion", tool_input=asked, tool_response={
            **asked, "answers": {q["question"]: "Keep feat-x's version"}})),
        stdout=out, root=repo)
    assert len(conflicts.open_conflicts(open_core(repo))) == 1
    assert "what was shown" in out.getvalue()
