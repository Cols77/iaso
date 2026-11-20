"""A job's preparation and model call end by the job's time limit (the owner, 2026-11-21: five
minutes; report-e8bbe3f7: a preparation spun for hours): the job ends with a ``deadline`` error
naming the slow step, a debug case opens at once, and the next prompt waits before running it
again. Its apply step is never cut short."""

from __future__ import annotations

import time

import pytest

from iaso import debug, timebox
from iaso.understand import jobs, queue, worker
from understand.test_worker_parallel import _enqueue, _setup


@pytest.fixture
def cases(monkeypatch):
    opened: list[dict] = []
    monkeypatch.setattr(debug, "open_case", lambda root, **kw: opened.append(kw) or kw["id"])
    monkeypatch.setattr(worker, "JOB_LIMIT_S", 0.5)
    return opened


def _slow(core, job):
    time.sleep(30)          # interrupted at the limit
    return dict(job.inputs)


@pytest.mark.parametrize("limit", [1, 3])      # one job after another, and calls sent together
def test_a_preparation_past_the_limit_ends_the_job_and_opens_a_case(
        repo, monkeypatch, cases, limit) -> None:
    core, _dispatcher, applied = _setup(repo, monkeypatch, limit, recompute=_slow)
    made = _enqueue(core, 2)
    t = time.monotonic()
    worker.run_once(core, "s1")
    assert time.monotonic() - t < 5 and applied == []
    for job in made:
        result = jobs.result(core.root, "s1", job.id)
        assert result.error.step == "deadline"
        assert result.error.message == "the job ran past its 0.5 s limit while preparing its inputs"
    assert cases[0]["id"] == "job-slow-a" and cases[0]["target"] == made[0].id
    assert not queue.due(result, 1, now=time.time())          # the next prompt waits


def test_a_model_call_past_the_limit_ends_the_job(repo, monkeypatch, cases) -> None:
    core, dispatcher, applied = _setup(repo, monkeypatch, 1)
    seen: list[float | None] = []

    def slow_run(job, *, system, user, schema, on_step):
        seen.append(timebox.left())
        time.sleep(30)

    monkeypatch.setattr(dispatcher, "run", slow_run)
    (job,) = _enqueue(core, 1)
    worker.run_once(core, "s1")
    assert seen and 0 < seen[0] <= 0.5             # the dispatcher's own timeout is cut to it
    assert jobs.result(core.root, "s1", job.id).error.message.endswith("waiting for the model")
    assert applied == [] and cases[0]["id"] == "job-slow-a"


def test_a_job_within_the_limit_is_untouched(repo, monkeypatch, cases) -> None:
    core, _dispatcher, applied = _setup(repo, monkeypatch, 1)
    made = _enqueue(core, 2)
    worker.run_once(core, "s1")
    assert applied == [j.id for j in made] and cases == []


def test_a_self_debug_job_has_no_such_limit(repo, monkeypatch, cases) -> None:
    """A self-debug job is an agent fixing code for many minutes (median 906 s): never cut."""
    def a_while(core, job):
        time.sleep(1.0)                 # twice the limit
        return dict(job.inputs)

    monkeypatch.setattr(worker, "UNLIMITED", ("a",))
    core, _dispatcher, applied = _setup(repo, monkeypatch, 1, recompute=a_while)
    (job,) = _enqueue(core, 1)
    worker.run_once(core, "s1")
    assert applied == [job.id] and cases == []
