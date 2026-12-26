from __future__ import annotations

import dataclasses
from importlib.util import find_spec

import pytest

from iaso.api import open_core
from iaso.understand import judge, verdict
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import StubJev, configure, fast_track_on
from understand.test_judge_cascade import world as world
from understand.test_judge_job import SESSION, log_prompt

pytestmark = pytest.mark.sr("SR-613", "SR-614")


@pytest.mark.parametrize("score", [.99, .1])     # the fast track, then the judge model
def test_uncited_matching_words_are_not_added_and_do_not_block_approval(world, monkeypatch, score):  # noqa: F811
    core = configure(world)
    fast_track_on(core, monkeypatch)
    words = core.index()["SR-001"].fields["statement"]
    core.log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "question": words, "answer": "Not " + words,
    })
    log_prompt(world, "Correction: never " + words, at="2026-10-06T11:00:00Z")
    core = open_core(world)
    job = judge.build(core, SESSION, records=["SR-001"])
    assert "Correction: never" not in verdict._dump(job.inputs)
    assert "Not " + words not in verdict._dump(job.inputs)
    model = FakeDispatcher({"judge": {"verdicts": [{"id": "SR-001", "verdict": "supported"}]}})
    result = verdict.cascade(core, job, system="judge", schema={}, decider=StubJev(score),
                             dispatcher=model)
    assert [v["verdict"] for v in result.answer["verdicts"]] == ["supported"]
    assert len(model.calls) == (score < .9)


@pytest.mark.parametrize(("count", "size"), [(1, 61000), (65, 900)])
def test_large_genuine_answers_hold_even_when_decider_would_clear(
    world, monkeypatch, count, size,  # noqa: F811
):
    core = configure(world)
    fast_track_on(core, monkeypatch)
    record = core.index()["SR-001"]
    for i in range(count):
        core.log_append("events", "question-answer", {
            "via": "question-tool", "question": f"Page latency {i}?",
            "answer": "Do not impose two seconds." + "a" * size,
            "asked": {"records": [{"id": record.id, "hash": record.hash}]},
        })
    core = open_core(world)
    job = judge.build(core, SESSION, records=[record.id])
    assert len(job.inputs["records"][0]["premise"]["answers"]) == count
    model = FakeDispatcher(reason="offline")
    decision = StubJev(.99)
    with pytest.raises(verdict.Waiting, match="too large"):
        verdict.cascade(core, job, system="judge", schema={}, decider=decision, dispatcher=model)
    assert not decision.calls and not model.calls


@pytest.mark.skipif(find_spec("iaso.understand.lineage") is None,
                    reason="the Stage 2 answer withdrawal interface is required")
def test_held_job_recomputes_after_oversized_answer_is_withdrawn(world):  # noqa: F811
    core = configure(world)
    record = core.index()["SR-001"]
    core.log_append("events", "question-answer", {
        "session": SESSION,
        "via": "question-tool",
        "question": "Which pages?",
        "answer": "Public pages " + "x" * verdict.INPUT_MAX,
        "asked": {"key": "scope", "records": [{"id": record.id, "hash": record.hash}]},
    })
    core = open_core(world)
    job = judge.build(core, SESSION, records=[record.id])
    decision = StubJev(.1)
    model = FakeDispatcher({"judge": {"verdicts": [{"id": record.id, "verdict": "supported"}]}})
    with pytest.raises(verdict.Waiting, match="too large"):
        verdict.cascade(core, job, system="judge", schema={}, decider=decision, dispatcher=model)
    assert not decision.calls and not model.calls

    core.log_append("events", "answer-unbound", {"key": "scope", "session": SESSION})
    core = open_core(world)
    retry = dataclasses.replace(job, inputs=judge.recompute(core, job))
    assert retry.inputs["records"][0]["hash"] == record.hash
    assert not retry.inputs["records"][0]["premise"].get("answers")
    result = verdict.cascade(core, retry, system="judge", schema={}, decider=decision,
                             dispatcher=model)
    assert len(model.calls) == 1 and not result.left
