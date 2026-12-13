"""report-6499b30c: a decision written from the owner's question-tool answer is judged with
that answer in its premise, not asked again, even when the logged answer names no record of
that decision in ``asked``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from iaso.api import open_core
from iaso.understand import premise
from understand import test_judge_cascade
from understand.test_judge_job import SESSION, decision_text

world = test_judge_cascade.world

QUESTION = "Should the loop keep that hold?"
LABEL = "Drop the hold in the loop too"
CHOSEN = LABEL + ": only a contradicting edit waits"


def _answer(root: Path) -> str:
    return open_core(root).log_append("events", "question-answer", {
        "session": SESSION, "question": QUESTION, "answer": LABEL, "via": "question-tool",
        "options": [{"label": LABEL, "description": "only a contradicting edit waits"},
                    {"label": "Keep it", "description": "edits wait"}]}).digest


def test_the_answer_to_a_decisions_question_is_in_its_premise(
        world: Path, write_record: Any) -> None:
    write_record(world, decision_text(1, QUESTION, CHOSEN, intent=1))
    digest = _answer(world)
    core = open_core(world)
    shown = premise.premise_of(core, core.index()["DEC-001"]).answers
    assert [a["digest"] for a in shown] == [digest]


def test_an_answer_in_the_same_session_to_another_question_is_in_the_premise(
        world: Path, write_record: Any) -> None:
    """Owner, 2026-11-09: any answer given in the session the record was spoken in counts, so a
    loop that follows into a worktree never asks again what was already answered."""
    write_record(world, decision_text(1, "Which cache?", CHOSEN, intent=1))
    digest = _answer(world)
    core = open_core(world)
    shown = premise.premise_of(core, core.index()["DEC-001"]).answers
    assert [a["digest"] for a in shown] == [digest]



def _intent_from_message(repo: Path, write_record: Any, at: str) -> Any:
    from understand.test_judge_job import intent_text, log_prompt

    digest = log_prompt(repo, "Round three: a new thing", at=at)
    write_record(repo, intent_text(1, "Round three: a new thing", "A new thing", prompt=digest))
    core = open_core(repo)
    return core, core.index()["INT-001"]


def test_an_earlier_rounds_answer_is_not_cited_for_a_later_messages_record(
        repo: Path, write_record: Any) -> None:
    """A round-2 answer in the session is not about round-3's new intent, spoken after it."""
    _answer(repo)                  # logged now, before the message below
    core, record = _intent_from_message(repo, write_record, "2999-01-01T00:00:00Z")
    assert premise.answer_entries(core, record) == []


def test_an_answer_given_after_the_records_message_is_cited(
        repo: Path, write_record: Any) -> None:
    digest = _answer(repo)         # logged now, after the message below
    core, record = _intent_from_message(repo, write_record, "2000-01-01T00:00:00Z")
    assert [e.digest for e in premise.answer_entries(core, record)] == [digest]
