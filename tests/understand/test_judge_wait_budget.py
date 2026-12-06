"""SR-325 EX-5, SR-185: a judge job that only waits (no judge can be reached, nothing was asked)
is not a failure of the job and opens no case; a judge job whose model was asked and failed
counts, and its retry really runs with the larger budget."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from iaso import debug
from iaso.api import open_core
from iaso.contracts import Job
from iaso.understand import dispatch, jobs, queue, verdict, worker
from understand import test_judge_cascade
from understand.fakes import FakeDispatcher
from understand.test_judge_cascade import configure
from understand.test_judge_job import build_job

world = test_judge_cascade.world   # the shared fixture

pytestmark = pytest.mark.sr("SR-325")


def _kind(seen: list[int], asked: bool) -> Any:
    def cascade(core: Any, job: Job, **context: Any) -> Any:
        seen.append(dispatch.budget_scale.get())
        wait = verdict.Waiting("no judge answered", "")
        wait.asked = asked
        raise wait

    return SimpleNamespace(cascade=cascade, Waiting=verdict.Waiting, schema={})


def _turn(run: Any, module: Any, job: Job) -> None:
    got = run._call(module, job)
    run._conclude(module, job, run._progress(job), got, jobs.now(), time.perf_counter())


def test_a_waiting_judge_is_no_failure_and_a_failed_one_retries_with_more_budget(
        repo: Path) -> None:
    run = worker._Pass(open_core(repo), "s1", "tok")
    job = Job(id="judge-0123", kind="judge", session="s1")
    seen: list[int] = []
    for _ in range(4):                       # nobody to ask: the job waits, four turns running
        _turn(run, _kind(seen, asked=False), job)
    assert jobs.result(repo, "s1", job.id).error.step == "dispatch"     # still said as waiting
    assert queue.consecutive_failures(repo, "s1") == 0
    assert debug.open_cases(repo) == []
    seen.clear()
    for _ in range(3):                       # the model was asked and failed: the job's failure
        _turn(run, _kind(seen, asked=True), job)
    assert seen == [1, 2, 3]                 # each retry with a larger budget than the last
    assert dispatch.budget_scale.get() == 1
    (row,) = debug.open_cases(repo)
    assert row["kind"] == "job-failed" and row["target"] == job.id


def _cascade(core: Any, model: FakeDispatcher) -> Any:
    job = build_job(core, ["INT-001", "SR-001"])
    return verdict.cascade(core, job, system="judge", schema={}, decider=None, dispatcher=model)


def test_waiting_says_whether_the_model_was_asked(world: Path) -> None:
    core = configure(world)
    with pytest.raises(verdict.Waiting) as unreachable:
        _cascade(core, FakeDispatcher(reason="no model answered"))
    assert unreachable.value.asked is False
    with pytest.raises(verdict.Waiting) as failed:
        _cascade(core, FakeDispatcher().failing("run", "timed out after 300 s"))
    assert failed.value.asked is True
