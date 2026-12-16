from __future__ import annotations

import time
from statistics import median

import pytest

from iaso.api import open_core
from iaso.understand import judge, verdict
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import StubJev, configure, fast_track_on
from understand.test_judge_cascade import world as world
from understand.test_judge_job import SESSION, intent_text, log_prompt, requirement_text

pytestmark = pytest.mark.sr("SR-613", "SR-614")


def test_both_models_get_uncited_owner_instructions(repo, write_record, monkeypatch):
    base = "Run the Windows suite without skips"
    question = "Which Windows checks?"
    digest = log_prompt(repo, base)
    write_record(repo, intent_text(1, base, base, prompt=digest, question=question))
    ids = [f"SR-{i:03d}" for i in range(1, 12)]
    for i in range(1, 12):
        write_record(repo, requirement_text(i, "Windows", base, intent=1))
    core = open_core(repo)
    core.log_append("events", "question-answer", {
        "session": SESSION, "via": "question-tool", "question": "Which wallpaper?",
        "answer": "Blue",
    })
    instructions = [
        "Except for four documented Windows skips.",
        "Correction: do not run Windows on Friday.",
        "Also include Windows ARM.",
        "Never require the Windows suite on holidays.",
    ]
    for i, text in enumerate(instructions):
        log_prompt(repo, text, at=f"2026-10-06T11:0{i}:00Z")
    core = configure(repo)
    fast_track_on(core, monkeypatch)
    core = open_core(repo)
    times = []
    for _ in range(11):
        started = time.perf_counter()
        job = judge.build(core, SESSION, records=ids)
        data = verdict._dump(job.inputs)
        times.append(time.perf_counter() - started)
    print(f"{len(data)} characters. Median preparation {1000 * median(times):.3f} ms")
    assert "Which wallpaper?" not in data
    assert all(text in data for text in instructions)

    class Decision(StubJev):
        def approval(self, premise, hypothesis, **kwargs):
            assert question in premise
            assert all(text in premise for text in instructions)
            assert "Which wallpaper?" not in premise
            return super().approval(premise, hypothesis, **kwargs)

    model = FakeDispatcher({"judge": lambda sub: {
        "verdicts": [{"id": r["id"], "verdict": "supported", "confidence": 0.99, "clear": True}
                     for r in sub.inputs["records"]],
    }})
    result = verdict.cascade(core, job, system="judge", schema={}, decider=Decision(.99),
                             dispatcher=model)
    (call,) = model.calls
    assert question in call["user"]
    assert all(text in call["user"] for text in instructions)
    assert "tradeoffs, timing and sources" in call["system"]
    assert {item["verdict"] for item in result.answer["verdicts"]} == {"waiting"}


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


def test_historical_worker_rebuild_gets_late_context(world):  # noqa: F811
    core = open_core(world)
    old = judge.build(core, SESSION, records=["SR-001"])
    log_prompt(world, "Exception: public pages may load within three seconds.",
               at="2026-10-06T11:00:00Z")
    rebuilt = judge.recompute(open_core(world), old)
    (entry,) = rebuilt["records"]
    assert entry["premise"]["review_candidates"][0]["text"].startswith("Exception:")
