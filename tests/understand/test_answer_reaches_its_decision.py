"""report-6499b30c: a decision written from the owner's question-tool answer is judged with
that answer in its premise, not asked again, even when the logged answer names no record of
that decision in ``asked``."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from plumb.api import open_core
from plumb.understand import premise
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
