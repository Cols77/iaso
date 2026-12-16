import pytest
from understand.test_judge_cascade import (  # noqa: F401
    FakeDispatcher,
    StubJev,
    configure,
    fast_track_on,
    world,
)

from iaso.api import open_core
from iaso.understand import judge, verdict


@pytest.mark.parametrize("n,size", [(1, 61000), (65, 900)])
def test_budget(world, monkeypatch, n, size):  # noqa: F811
    core = configure(world)
    fast_track_on(core, monkeypatch)
    rec = core.index()["SR-001"]
    for i in range(n):
        core.log_append(
            "events",
            "question-answer",
            dict(
                via="question-tool",
                question=f"Page latency {i}?",
                answer="Do not impose two seconds." + "a" * size,
                asked=dict(records=[dict(id=rec.id, hash=rec.hash)]),
            ),
        )
    core = open_core(world)
    job = judge.build(core, "test", records=[rec.id])
    model = FakeDispatcher(reason="offline")
    decider = StubJev(0.99)
    try:
        result = verdict.cascade(
            core, job, system="judge", schema={}, decider=decider, dispatcher=model
        )
        clear = len(result.answer["verdicts"])
    except verdict.Waiting:
        clear = 0
    assert (len(decider.calls), len(model.calls), clear) == (2, 0, 1)
    expected_size = 61973 if n == 1 else 72904
    assert len(verdict._dump(job.inputs)) == expected_size
