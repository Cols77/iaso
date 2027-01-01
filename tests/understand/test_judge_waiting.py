"""SR-185: when the verdict cascade answers some records of a judge job and cannot answer the
rest (model unreachable, request too large, answer out of schema), the verdicts it has are
applied at once, the rest wait as a job of their own, and one line says so once. The model is a
stub."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from iaso.api import open_core
from iaso.contracts import DispatchError
from understand import test_judge_cascade
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import (
    configure,
    fast_track_on,
)
from understand.test_judge_job import SESSION, build_job, verdict_answer

world = test_judge_cascade.world   # the shared fixture

pytestmark = pytest.mark.sr("SR-245")


def intent_only(step: str = "start", cause: str = "no model answered") -> FakeDispatcher:
    """The judge model gives the intent's verdict and fails on anything else."""
    return FakeDispatcher({"judge": lambda job: verdict_answer(("INT-001", "supported", 0.9))
                           if [r["id"] for r in job.inputs["records"]] == ["INT-001"]
                           else DispatchError(step, cause)})


def cascade(core: Any, model: FakeDispatcher) -> Any:
    from iaso.understand import verdict

    job = build_job(core, ["INT-001", "SR-001"])
    return verdict.cascade(core, job, system="judge", schema={}, dispatcher=model)


@pytest.fixture
def partly(world: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    from iaso.understand import verdict

    monkeypatch.setattr(verdict, "_split", lambda job, entries: [[e] for e in entries])

    def run(model: FakeDispatcher) -> Any:
        core = configure(world)
        return core, cascade(core, model)

    return run


def test_ex1_one_record_is_judged_and_the_unreachable_model_leaves_the_other(partly: Any) -> None:
    core, done = partly(intent_only())
    assert [v["id"] for v in done.answer["verdicts"]] == ["INT-001"]
    assert [e["id"] for e in done.left] == ["SR-001"]
    assert "is waiting" in done.line and "SR-001" in done.line and "no model answered" in done.line


def test_ex1_the_worker_logs_the_verdict_keeps_the_rest_and_says_it_to_the_agent(
        world: Path, partly: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from iaso.understand import jobs, queue, worker

    model = intent_only()
    monkeypatch.setattr("iaso.understand.dispatch.configured", lambda core, **kw: model)
    core = configure(world)
    queue.enqueue(core, build_job(core, ["INT-001", "SR-001"]))
    assert worker.run_once(open_core(world), SESSION)
    root = Path(core.root)
    logged = {e.payload["id"]: e.payload for e in open_core(world).events() if e.kind == "verdict"}
    assert list(logged) == ["INT-001"] and logged["INT-001"]["by"] == "model"
    waiting = [j for j in jobs.queued(root, SESSION)
               if [r["id"] for r in j.inputs["records"]] == ["SR-001"]]
    assert len(waiting) == 1
    notes = (root / ".iaso" / "session" / SESSION / "agent_notes.json").read_text("utf-8")
    assert "SR-001" in notes


def test_ex2_an_answer_out_of_schema_is_a_wait_with_the_same_line(partly: Any) -> None:
    _, done = partly(intent_only("schema", "verdicts: required"))
    assert [e["id"] for e in done.left] == ["SR-001"]
    assert "is waiting" in done.line and "verdicts: required" in done.line


def test_ex2_with_no_verdict_at_all_the_job_waits_instead_of_failing(world: Path) -> None:
    from iaso.understand import verdict

    core = configure(world)
    model = FakeDispatcher().failing("schema", "verdicts: required")
    with pytest.raises(verdict.Waiting) as wait:
        cascade(core, model)
    assert "verdicts: required" in wait.value.line


def test_ex3_a_request_too_large_waits_with_the_size_in_the_line(world: Path,
                                                                  partly: Any) -> None:
    cause = "the request is 900000 characters, too large"
    _, done = partly(intent_only("start", cause))
    assert [e["id"] for e in done.left] == ["SR-001"]
    assert "900000 characters, too large" in done.line
    again = cascade(open_core(world), intent_only("start", cause))
    assert again.line == ""                                  # said once


def test_ex4_every_record_answered_nothing_waits_and_no_line(partly: Any) -> None:
    model = FakeDispatcher({"judge": lambda job: verdict_answer(
        *((r["id"], "supported", 0.9) for r in job.inputs["records"]))})
    _, done = partly(model)
    assert done.left == () and done.line == ""
    assert sorted(v["id"] for v in done.answer["verdicts"]) == ["INT-001", "SR-001"]


def test_ex9_no_outage_notice_when_every_record_has_a_verdict(world: Path, monkeypatch) -> None:
    core = configure(world)
    fast_track_on(core, monkeypatch)
    model = FakeDispatcher({"judge": verdict_answer(
        ("INT-001", "beyond", 0.9), ("SR-001", "contradicts", 0.9))})

    done = cascade(core, model)

    assert done.left == () and done.line == ""
    assert {v["id"] for v in done.answer["verdicts"]} == {"INT-001", "SR-001"}
