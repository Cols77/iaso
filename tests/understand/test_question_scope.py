"""SR-361, INT-119: a session is told to ask only the judge's questions about records its own
branch changes compared with main; the rest wait in /iaso status, and a session in main's
checkout is told to ask none (DEC-420, DEC-421)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import git

from iaso.api import open_core
from iaso.hosts.claude_code import stop
from iaso.present import insights
from iaso.understand import files, judge
from understand.test_judge_job import SESSION, requirement_text

pytestmark = [pytest.mark.sr("SR-361"), pytest.mark.work_scope]

ASK_1 = "Should totals round up or to the nearest cent?"
ASK_2 = "Should the receipt show the tax line?"


def _asks(root: Path) -> None:
    """The judge's open questions in one session folder, one on SR-001 and one on SR-002."""
    index = open_core(root).index()
    files.write_json_atomic(judge.questions_path(root, SESSION), [
        {"key": judge.question_key(text), "job": "judge-0000000000000000",
         "records": [{"id": rid, "hash": index[rid].hash}], "question": text, "header": "Totals",
         "options": [{"label": "Up", "description": ""}, {"label": "Nearest", "description": ""}]}
        for text, rid in ((ASK_1, "SR-001"), (ASK_2, "SR-002"))])


@pytest.fixture
def two_records(repo: Path, write_record) -> Path:
    write_record(repo, requirement_text(1, "Totals are rounded", "Totals round to the cent"))
    write_record(repo, requirement_text(2, "Receipts list items", "A receipt lists each item"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "records")
    return repo


def _branch_changing_sr001(repo: Path, tmp_path: Path) -> Path:
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "work", str(wt))
    record = next((wt / ".iaso" / "requirements").glob("SR-001*.md"))
    record.write_text(record.read_text(encoding="utf-8").replace(
        "round to the cent", "round up to the next cent"), encoding="utf-8")
    git(wt, "commit", "-qam", "round up")
    return wt


def test_a_session_is_told_to_ask_only_about_records_its_branch_changes(
        two_records: Path, tmp_path: Path) -> None:
    wt = _branch_changing_sr001(two_records, tmp_path)
    _asks(wt)
    assert judge.work_ids(open_core(wt)) == {"SR-001"}
    assert [q["question"] for q in judge.to_ask(open_core(wt), SESSION)] == [ASK_1]
    # the other question still waits for the owner, only no session is pushed to ask it
    assert {q["question"] for q in judge.open_questions(open_core(wt), SESSION)} == {ASK_1, ASK_2}


def test_a_session_in_mains_checkout_is_told_to_ask_none(two_records: Path) -> None:
    write = two_records / ".iaso" / "requirements"
    record = next(write.glob("SR-001*.md"))
    record.write_text(record.read_text(encoding="utf-8") + "\n", encoding="utf-8")  # uncommitted
    _asks(two_records)
    assert judge.work_ids(open_core(two_records)) == set()
    assert judge.to_ask(open_core(two_records), SESSION) == []


def test_session_start_names_only_a_question_on_the_branchs_work(two_records: Path,
                                                                  tmp_path: Path) -> None:
    wt = _branch_changing_sr001(two_records, tmp_path)
    _asks(wt)
    line = insights._questions_line(open_core(wt))
    assert line is not None and ASK_1 in line.text and ASK_2 not in line.text
    _asks(two_records)
    assert insights._questions_line(open_core(two_records)) is None


def test_a_landing_question_filed_in_cli_is_asked_by_the_session_working_on_its_record(
        two_records: Path, tmp_path: Path) -> None:
    """A branch's question withdrawn at its merge and filed again by the landing's judge in the
    ``cli`` session (in main's checkout) is asked by the next session working on its record."""
    index = open_core(two_records).index()
    files.write_json_atomic(judge.questions_path(two_records, files.CLI_SESSION), [
        {"key": judge.question_key(ASK_1), "job": "judge-0000000000000001",
         "records": [{"id": "SR-001", "hash": index["SR-001"].hash}], "question": ASK_1,
         "header": "Totals",
         "options": [{"label": "Up", "description": ""}, {"label": "Nearest", "description": ""}]}])
    wt = _branch_changing_sr001(two_records, tmp_path)
    assert [q["question"] for q in judge.to_ask(open_core(wt), SESSION)] == [ASK_1]
    assert judge.to_ask(open_core(two_records), SESSION) == []   # main's checkout: no work


def test_the_questions_ended_sessions_left_are_read_in_one_pass_over_the_sessions(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Case hook-question-answer-e98405d1: each question left over read every session's folder
    and git's branch list again, 76 s at each turn's end in a checkout with 126 sessions."""
    from collections import Counter

    from iaso import questions

    wt = _branch_changing_sr001(two_records, tmp_path)
    version = open_core(wt).index()["SR-001"].hash
    left = [{"key": judge.question_key(text), "job": "judge-0000000000000000", "branch": "work",
             "records": [{"id": "SR-001", "hash": version}], "question": text, "header": "Totals",
             "options": [{"label": "Up", "description": ""}]}
            for text in ("Round the tax?", "Round the total?", "Round each line?")]
    for i in range(5):      # the session's own by the store, held only in the ended ones' files
        files.write_json_atomic(judge.questions_path(wt, f"ended-{i}"), left[i % 3:i % 3 + 1])
    for q in left:
        questions.raise_(wt, SESSION, q["key"], ["SR-001"])
    read, git_calls = Counter(), []
    real_open, real_git = judge.open_questions, judge._git
    monkeypatch.setattr(judge, "open_questions", lambda core, session, **kw: (
        read.update([session]) or real_open(core, session, **kw)))
    monkeypatch.setattr(judge, "_git", lambda root, *a: (
        git_calls.append(a[0]) or real_git(root, *a)))
    asked = [q["key"] for q in judge.to_ask(open_core(wt), SESSION)]
    assert asked == sorted(left[i % 3]["key"] for i in range(5)), "each left question, in order"
    assert max(read.values()) == 1 and len(read) >= 6, f"a session was read again: {read}"
    assert git_calls.count("for-each-ref") == 1, git_calls


def test_another_checkouts_questions_are_not_judged_unless_one_is_on_this_branchs_records(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Judging a checkout's questions computes record statuses and reads every log: a turn's
    end paid it for each of 80 checkouts and then dropped what it read."""
    index = open_core(two_records).index()
    files.write_json_atomic(judge.questions_path(two_records, files.CLI_SESSION), [
        {"key": judge.question_key(ASK_2), "job": "judge-0000000000000001",
         "records": [{"id": "SR-002", "hash": index["SR-002"].hash}], "question": ASK_2,
         "header": "Totals", "options": [{"label": "Up", "description": ""}]}])
    wt = _branch_changing_sr001(two_records, tmp_path)
    judged, real = [], judge.open_questions
    monkeypatch.setattr(judge, "open_questions", lambda core, session, **kw: (
        judged.append(session) or real(core, session, **kw)))
    assert judge.to_ask(open_core(wt), SESSION) == []
    assert files.CLI_SESSION not in judged


def test_another_checkout_is_not_opened_for_a_question_already_answered(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = judge.question_key(ASK_1)
    index = open_core(two_records).index()
    files.write_json_atomic(judge.questions_path(two_records, files.CLI_SESSION), [
        {"key": key, "job": "judge-0000000000000001",
         "records": [{"id": "SR-001", "hash": index["SR-001"].hash}], "question": ASK_1,
         "header": "Totals", "options": [{"label": "Up", "description": ""}]}])
    wt = _branch_changing_sr001(two_records, tmp_path)
    judged, real = [], judge.open_questions
    monkeypatch.setattr(judge, "open_questions", lambda core, session, **kw: (
        judged.append(session) or real(core, session, **kw)))
    assert [q["key"] for q in judge.to_ask(open_core(wt), SESSION)] == [key]
    assert files.CLI_SESSION in judged
    judged.clear()
    open_core(two_records).log_append("events", "question-answer", {
        "session": "s-other", "question": ASK_1, "answer": "Up", "asked": {"key": key}})
    assert judge.to_ask(open_core(wt), SESSION) == []
    assert files.CLI_SESSION not in judged


@pytest.mark.sr("SR-310")
def test_the_waiting_questions_are_not_counted_past_the_hooks_budget(
        two_records: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _branch_changing_sr001(two_records, tmp_path)
    _asks(wt)
    ctx, skipped = SimpleNamespace(root=wt, session_id=SESSION), []
    monkeypatch.setattr(stop, "time_left_s", lambda ctx: 5.0)
    assert stop._questions_in_time(ctx, open_core(wt), skipped) and not skipped
    monkeypatch.setattr(stop, "time_left_s", lambda ctx: 0.0)
    monkeypatch.setattr(judge, "to_ask", lambda *a: pytest.fail("counted past the budget"))
    assert stop._questions_in_time(ctx, open_core(wt), skipped) == []
    assert skipped == ["judge questions"]

