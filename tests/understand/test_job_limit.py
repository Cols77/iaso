"""A job's preparation and model call end by the job's time limit, ``understand.job_limit_s``
(the owner, 2026-11-21: five minutes; report-e8bbe3f7: a preparation spun for hours): the job
ends with a ``deadline`` error naming the slow step. It is one failure in a row like any other
(the owner, 2026-11-22): each retry gets a longer limit, the third in a row opens the one case,
and a timeout the environment caused counts for nothing. Its apply step is never cut short."""

from __future__ import annotations

import time

import pytest

from iaso import debug, timebox
from iaso.contracts import timed_out
from iaso.understand import jobs, queue, worker
from understand.test_worker_parallel import Core, _enqueue, _setup


@pytest.fixture
def cases(monkeypatch):
    opened: list[dict] = []
    monkeypatch.setattr(debug, "open_case", lambda root, **kw: opened.append(kw) or kw["id"])
    monkeypatch.setattr(worker, "ALARM_GRACE_S", 0.1)
    return opened


def _limited(repo, monkeypatch, parallel, **kind):
    _core, dispatcher, applied = _setup(repo, monkeypatch, parallel, **kind)
    config = repo / ".iaso" / "config.yaml"
    config.write_text(config.read_text(encoding="utf-8") + "  job_limit_s: 0.5\n",
                      encoding="utf-8")
    return Core(repo), dispatcher, applied


def _slow(core, job):
    time.sleep(30)          # interrupted at the limit
    return dict(job.inputs)


def test_the_limit_is_a_setting_of_five_minutes() -> None:
    from iaso.config import UnderstandConfig

    assert UnderstandConfig().job_limit_s == 300


@pytest.mark.parametrize("parallel", [1, 3])      # one job after another, and calls sent together
def test_a_preparation_past_the_limit_is_one_failure_and_the_third_opens_the_case(
        repo, monkeypatch, cases, parallel) -> None:
    core, _dispatcher, applied = _limited(repo, monkeypatch, parallel, recompute=_slow)
    made = _enqueue(core, 3)
    t = time.monotonic()
    worker.run_once(core, "s1")
    assert time.monotonic() - t < 10 and applied == []
    said = [jobs.result(core.root, "s1", job.id).error for job in made]
    assert {e.step for e in said} == {"deadline"}
    assert all(e.message.endswith("limit while preparing its inputs") for e in said)
    assert said[0].message == "the job ran past its 0.5 s limit while preparing its inputs"
    if parallel == 1:       # each retry after a failure in a row has a longer limit
        assert [e.message.split(" s limit")[0].split()[-1] for e in said] == ["0.5", "1", "1.5"]
    assert queue.consecutive_failures(repo, "s1") == 3
    assert [c["id"] for c in cases] == [f"job-{made[2].id}"]        # one case, at the third
    assert not queue.due(jobs.result(core.root, "s1", made[2].id), 3, now=time.time())


def test_a_model_call_past_the_limit_is_one_failure_and_opens_no_case(
        repo, monkeypatch, cases) -> None:
    core, dispatcher, applied = _limited(repo, monkeypatch, 1)
    seen: list[float | None] = []

    def slow_run(job, *, system, user, schema, on_step):
        seen.append(timebox.left())
        time.sleep(30)

    monkeypatch.setattr(dispatcher, "run", slow_run)
    (job,) = _enqueue(core, 1)
    worker.run_once(core, "s1")
    assert seen and 0 < seen[0] <= 0.5             # the dispatcher's own timeout is cut to it
    assert jobs.result(core.root, "s1", job.id).error.message.endswith("waiting for the model")
    assert applied == [] and cases == [] and queue.consecutive_failures(repo, "s1") == 1


def test_a_timeout_the_environment_caused_counts_for_nothing(repo, monkeypatch, cases) -> None:
    core, dispatcher, applied = _limited(repo, monkeypatch, 1)
    # the host answers by itself just past the limit: a slow machine must not ring first
    monkeypatch.setattr(worker, "ALARM_GRACE_S", 10)

    def limited_host(job, *, system, user, schema, on_step):
        time.sleep(timebox.left() + 0.02)
        raise timed_out(0.5, "API Error: You've hit your usage limit")

    monkeypatch.setattr(dispatcher, "run", limited_host)
    made = _enqueue(core, 3)
    worker.run_once(core, "s1")
    for job in made:
        message = jobs.result(core.root, "s1", job.id).error.message
        assert message.startswith("the job ran past its 0.5 s limit while waiting for the model")
        assert "usage limit" in message
    assert queue.consecutive_failures(repo, "s1") == 0 and cases == []


def test_a_job_within_the_limit_is_untouched(repo, monkeypatch, cases) -> None:
    core, _dispatcher, applied = _limited(repo, monkeypatch, 1)
    made = _enqueue(core, 2)
    worker.run_once(core, "s1")
    assert applied == [j.id for j in made] and cases == []


def test_a_self_debug_job_has_no_such_limit(repo, monkeypatch, cases) -> None:
    """A self-debug job is an agent fixing code for many minutes (median 906 s): never cut."""
    def a_while(core, job):
        time.sleep(1.0)                 # twice the limit
        return dict(job.inputs)

    monkeypatch.setattr(worker, "UNLIMITED", ("a",))
    core, _dispatcher, applied = _limited(repo, monkeypatch, 1, recompute=a_while)
    (job,) = _enqueue(core, 1)
    worker.run_once(core, "s1")
    assert applied == [job.id] and cases == []
