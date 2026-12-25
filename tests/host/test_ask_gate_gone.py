"""SR-378 EX-2: an unanswered judge question refuses no edit and no shell command, and the
guard does not work the open questions out (case hook-question-answer-e98405d1)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from host.test_answer_rejudge import ASK, judge_asks, world  # noqa: F401
from understand.test_judge_job import SESSION

from iaso.hosts.claude_code import pretool
from iaso.understand import judge

pytestmark = pytest.mark.sr("SR-378")

MAIN = {"session_id": SESSION}


def test_ex2_an_open_judge_question_lets_an_unrelated_edit_through(
        world: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    judge_asks(world, (ASK, ["SR-001"]))
    edit = {"file_path": "src/other.py", "old_string": "a", "new_string": "b"}
    assert pretool.decide(world, SESSION, "Edit", edit, MAIN) == {}
    assert pretool.decide(world, SESSION, "Bash", {"command": "echo b > src/other.py"},
                          MAIN) == {}
    assert pretool.decide(world, SESSION, "AskUserQuestion", {}, MAIN) == {}


def test_the_guard_never_works_out_the_open_questions(
        world: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """Once a question had been asked, every later call listed the open questions: 12 to 22 s
    on this repository, over the host's 10 s, so the guard was cut and the call ran unchecked."""
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")
    judge_asks(world, (ASK, ["SR-001"]))
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(json.dumps({
        "timestamp": (datetime.now(UTC) + timedelta(minutes=1)).isoformat(),
        "message": {"content": [{"type": "tool_use", "name": "AskUserQuestion"}]}},
        separators=(",", ":")) + "\n", encoding="utf-8")
    data = {**MAIN, "transcript_path": str(transcript)}
    listed: list[str] = []
    monkeypatch.setattr(judge, "to_ask", lambda *a, **k: listed.append("listed") or [])
    for tool, given in (("Bash", {"command": "git status"}),
                        ("Edit", {"file_path": "src/other.py", "old_string": "a",
                                  "new_string": "b"}),
                        ("AskUserQuestion", {})):
        assert pretool.decide(world, SESSION, tool, given, data) == {}
    assert listed == []
