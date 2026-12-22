"""INT-161 P9, P10, P11 (SR-540, SR-541, SR-542): one question store in git's shared folder,
asked by the right session; a later judge question stops the session and refuses edits of the
questioned records' code; unanswered questions are archived after 14 days.

New interface: ``iaso.questions`` with ``raise_(root, session, key, records, at=None)``,
``for_session(root, session, branch=None, records_touched=()) -> list[dict]`` (the questions
that session asks), ``answer(root, key)``, ``archive_old(root, now)``, ``archived(root)``,
``oldest_wait_days(root, now) -> int | None``, ``open_(root) -> list[dict]``,
``blocks_edit(root, session, path) -> str`` (a refusal text or "")."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from conftest import git

NOW = datetime(2026, 12, 12, tzinfo=UTC)


def at(days: int) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.mark.sr("SR-540")
def test_ex1_a_question_raised_from_the_command_line_inside_a_copy_is_asked_by_its_session(
        repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "k1", ["SR-001"])
    assert [q["key"] for q in questions.for_session(repo, "A")] == ["k1"]
    assert questions.for_session(repo, "B") == []
    assert (repo / ".git" / "iaso-questions").exists()


@pytest.mark.sr("SR-540")
def test_ex2_an_ended_sessions_question_is_asked_by_the_next_session_on_its_loop(
        repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "B", "k2", ["SR-002"])
    questions.end_session(repo, "B")
    got = questions.for_session(repo, "C", records_touched=["SR-002"])   # C reopened the loop
    assert [q["key"] for q in got] == ["k2"]
    assert questions.for_session(repo, "D", records_touched=["SR-009"]) == []


@pytest.mark.sr("SR-540")
def test_ex3_two_live_sessions_never_ask_the_same_question_and_an_answer_closes_it(
        repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "k3", ["SR-003"])
    assert [q["key"] for q in questions.for_session(repo, "E", records_touched=["SR-003"])] == []
    questions.answer(repo, "k3")
    assert questions.for_session(repo, "A") == []
    assert questions.open_(repo) == []


@pytest.mark.sr("SR-541")
def test_ex1_an_edit_of_a_questioned_records_code_is_refused_until_answered(
        repo: Path, write_record) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "k4", ["SR-001"], at=at(1))
    reason = questions.blocks_edit(repo, "A", "src/app.py", linked={"SR-001": ["src/app.py"]})
    assert reason
    questions.answer(repo, "k4")
    assert questions.blocks_edit(repo, "A", "src/app.py", linked={"SR-001": ["src/app.py"]}) == ""


@pytest.mark.sr("SR-541")
def test_ex2_an_edit_of_code_linked_to_no_questioned_record_goes_through(repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "k5", ["SR-001"], at=at(1))
    assert questions.blocks_edit(repo, "A", "src/other.py",
                                 linked={"SR-001": ["src/app.py"]}) == ""


@pytest.mark.sr("SR-541")
def test_building_waits_for_the_judge_on_its_records(repo: Path) -> None:
    from iaso import questions

    assert questions.judge_pending(repo, ["SR-001"]) in (True, False)
    questions.mark_judging(repo, "SR-001")
    assert questions.judge_pending(repo, ["SR-001"]) is True


@pytest.mark.sr("SR-542")
def test_ex1_a_question_unanswered_for_15_days_is_archived_and_never_asked_again(
        repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "old", ["SR-001"], at=at(15))
    questions.raise_(repo, "A", "new", ["SR-002"], at=at(3))
    questions.archive_old(repo, NOW)
    assert [q["key"] for q in questions.archived(repo)] == ["old"]
    assert [q["key"] for q in questions.for_session(repo, "A")] == ["new"]


@pytest.mark.sr("SR-542")
def test_ex2_a_question_on_a_superseded_record_is_archived_at_once(
        repo: Path, write_record) -> None:
    from core.test_log_compaction import superseding

    from iaso import questions

    superseding(repo, write_record)
    questions.raise_(repo, "A", "sup", ["SR-001"], at=at(0))
    questions.archive_old(repo, NOW)
    assert [q["key"] for q in questions.archived(repo)] == ["sup"]


@pytest.mark.sr("SR-542")
def test_a_question_whose_records_are_stored_as_dicts_is_archived_not_crashed(repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "dicts", [dict(id="SR-001")], at=at(15))  # type: ignore[list-item]
    questions.archive_old(repo, NOW)
    assert [q["key"] for q in questions.archived(repo)] == ["dicts"]


@pytest.mark.sr("SR-542")
def test_ex3_status_says_how_long_the_oldest_question_has_waited(repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "q3", ["SR-001"], at=at(3))
    questions.raise_(repo, "A", "q1", ["SR-002"], at=at(1))
    assert questions.oldest_wait_days(repo, NOW) == 3
    git(repo, "status")


@pytest.mark.sr("SR-541")
def test_an_edit_by_absolute_path_inside_a_work_copy_is_refused_like_one_in_main(
        repo: Path) -> None:
    from iaso import questions, workcopy

    (repo / "src").mkdir()
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "app")
    copy = workcopy.make(repo, "debug", "e1", {}, free_gb=99)
    questions.raise_(repo, "A", "k9", ["SR-001"], at=at(1))
    linked = {"SR-001": ["src/app.py"]}
    assert questions.blocks_edit(repo, "A", str(copy / "src" / "app.py"), linked=linked)
    assert questions.blocks_edit(repo, "A", str(repo / "src" / "app.py"), linked=linked)
    assert questions.blocks_edit(repo, "A", str(copy / ".iaso" / "x.md"), linked=linked) == ""


@pytest.mark.sr("SR-542")
def test_a_question_whose_records_the_judge_is_still_reading_stays_out_of_the_archive(
        repo: Path) -> None:
    from iaso import questions

    questions.raise_(repo, "A", "old-k", ["SR-001"], at=at(20))
    questions.mark_judging(repo, "SR-001")      # the owner answered; the closing is pending
    questions.archive_old(repo, NOW)
    assert [q["key"] for q in questions.open_(repo)] == ["old-k"]
    questions.done_judging(repo, "SR-001")
    questions.archive_old(repo, NOW)
    assert questions.open_(repo) == []
