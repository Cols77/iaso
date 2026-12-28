from __future__ import annotations

import dataclasses
from importlib.util import find_spec

import pytest

from iaso.api import open_core
from iaso.understand import judge, premise, verdict
from understand.fakes import FakeDispatcher, as_worker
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
    assert not decision.calls and "judge" not in {c["kind"] for c in model.calls}
    model.calls.clear()

    core.log_append("events", "answer-unbound", {"key": "scope", "session": SESSION})
    core = open_core(world)
    retry = dataclasses.replace(job, inputs=judge.recompute(core, job))
    assert retry.inputs["records"][0]["hash"] == record.hash
    assert not retry.inputs["records"][0]["premise"].get("answers")
    result = verdict.cascade(core, retry, system="judge", schema={}, decider=decision,
                             dispatcher=model)
    assert len(model.calls) == 1 and not result.left


SAID, TIED = 1760000000.0, 1770000000.0          # 2025-10-09T08:53:20Z, and months later


@pytest.mark.sr("SR-613")
def test_each_message_and_answer_carries_when_the_owner_gave_it(world):  # noqa: F811
    """To the second, and an answer tied to the record later keeps its own time."""
    core = open_core(world)
    record = core.index()["SR-001"]
    core.log_append_many("events", [("question-answer", {
        "session": SESSION, "via": "question-tool", "question": "Which pages?",
        "answer": "Public pages"})], at=SAID)
    core = open_core(world)
    source = next(e.digest for e in core.events() if e.kind == "question-answer")
    core.log_append_many("events", [("answer-bound", {
        "answer": source, "asked": {"records": [{"id": record.id, "hash": record.hash}]}})],
        at=TIED)
    given = judge.build(open_core(world), SESSION,
                        records=[record.id]).inputs["records"][0]["premise"]
    assert [m["date"] for m in given["messages"]] == ["2026-10-06T10:00:00Z"]
    assert [a["date"] for a in given["answers"]] == ["2025-10-09T08:53:20Z"]


@pytest.mark.sr("SR-613")
def test_a_typed_answer_has_its_messages_time_and_an_unknown_time_is_left_out(
        world):  # noqa: F811
    typed = log_prompt(world, "every page", at="2026-10-07T09:08:07Z")
    core = open_core(world)
    read = {"via": "read", "session": SESSION}
    with as_worker(world, SESSION):
        core.log_append_many("events", [
            ("pre-intent", {**read, "text": "every page", "message_digest": typed}),
            ("pre-intent", {**read, "text": "no", "message_digest": "sha256:" + "0" * 64})],
            at=TIED)
    core = open_core(world)
    got = {e.payload["text"]: premise.said_on(core, e)
           for e in core.events() if e.kind == "pre-intent"}
    assert got == {"every page": {"date": "2026-10-07T09:08:07Z"}, "no": {}}


@pytest.mark.sr("SR-613")
def test_the_dates_leave_the_premises_fingerprint_as_it_was():
    def given(**date):
        return {"messages": [{"digest": "sha256:aa", "text": "x", **date}],
                "answers": [{"digest": "sha256:bb", "question": "q", "options": [],
                             "answer": "a", **date}]}
    assert premise.input_digest(given(date="2026-10-07T09:08:07Z")) == \
        premise.input_digest(given())
