"""``clarify --wait`` hands over the judge's open questions the card and the stop hook count,
also when the session has no owner message to check (report-541a708b)."""

from __future__ import annotations

from pathlib import Path

from host.test_answer_rejudge import ASK, judge_asks, world  # noqa: F401
from understand.fakes import engine_standins  # noqa: F401 - the fixture
from understand.test_judge_job import SESSION

from plumb.api import open_core
from plumb.understand import cmd_clarify, judge


def test_wait_asks_the_open_questions_when_no_prompt_is_logged(
        world: Path, monkeypatch) -> None:  # noqa: F811
    judge_asks(world, (ASK, ["SR-001"]))
    monkeypatch.setattr(judge, "work_ids", lambda core: {"SR-001"})
    monkeypatch.setattr(cmd_clarify, "latest_prompt", lambda core, session: None)
    core = open_core(world)
    assert judge.to_ask(core, SESSION)
    out = cmd_clarify.wait(core, SESSION)
    assert out.state == "ask"
    assert [q["question"] for q in out.questions] == [ASK]
