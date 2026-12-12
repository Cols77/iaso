"""INT-161 SR-540, driven as sessions drive it: through the hook entry points, in a work copy
on a branch that changes SR-001."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from conftest import git
from host.test_stop import _block, run_stop, start_turn
from understand.test_judge_job import SESSION

from iaso import questions
from iaso.api import open_core
from iaso.hosts.claude_code import session_end, stop
from iaso.understand import files, judge

world = importlib.import_module("host.test_answer_rejudge").world
ASK = importlib.import_module("host.test_answer_rejudge").ASK

pytestmark = pytest.mark.sr("SR-540")


@pytest.fixture(autouse=True)
def attended(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ATTENDED", "1")


@pytest.fixture
def copy(world: Path, tmp_path: Path) -> Path:  # noqa: F811
    git(world, "add", "-A")
    git(world, "commit", "-q", "-m", "records")
    wt = tmp_path / "wt"
    git(world, "worktree", "add", "-q", "-b", "work", str(wt))
    record = next((wt / ".iaso" / "requirements").glob("SR-001*.md"))
    record.write_text(record.read_text(encoding="utf-8").replace("two seconds", "one second"),
                      encoding="utf-8")
    git(wt, "commit", "-qam", "faster")
    return wt


def _leave(copy: Path, session: str) -> None:
    """The judge's question of ``session``'s file, listed in the shared store as the judge does
    (a command-line run files it under the session that ran it)."""
    index = open_core(copy).index()
    files.write_json_atomic(judge.questions_path(copy, session), [{
        "key": judge.question_key(ASK), "job": "judge-0000000000000000",
        "records": [{"id": "SR-001", "hash": index["SR-001"].hash}], "question": ASK,
        "header": "Which pages",
        "options": [{"label": "Public pages (Recommended)", "description": "Only those."},
                    {"label": "Every page", "description": "All of them."}]}])
    judge._share(open_core(copy), session, judge.open_questions(open_core(copy), session))


def test_a_command_line_runs_question_is_asked_to_the_session_it_ran_in(
        copy: Path, hook_input, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IASO_SESSION_ID", "A")
    _leave(copy, files.CLI_SESSION)
    assert [q["session"] for q in questions.open_(copy)] == ["A"]
    start_turn(copy, "A")
    assert _block(run_stop(copy, hook_input, session="A")) == stop.ASK_WAITING.format(n=1, s="")
    start_turn(copy, "B")
    assert _block(run_stop(copy, hook_input, session="B")) is None   # not B's to ask


def test_a_question_an_ended_session_left_is_asked_to_the_next_one_on_the_branch(
        copy: Path, hook_input) -> None:
    _leave(copy, SESSION)
    import io
    assert session_end.main(stdin=io.StringIO(hook_input("SessionEnd", session_id=SESSION)),
                            stdout=io.StringIO(), root=copy) == 0
    start_turn(copy, "C")   # a new session opens the branch; it has edited nothing yet
    assert _block(run_stop(copy, hook_input, session="C")) == stop.ASK_WAITING.format(n=1, s="")
