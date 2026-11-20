"""report-a7830a1c: which failed jobs the next prompt runs again (queue.due)."""

from __future__ import annotations

import calendar
import time

from iaso.contracts import JobError, JobResult
from iaso.understand import queue

AT = "2026-11-21T10:00:00Z"
T = calendar.timegm(time.strptime(AT, "%Y-%m-%dT%H:%M:%SZ"))


def failed(message: str, step: str = "dispatch") -> JobResult:
    return JobResult(job="j", status="error", error=JobError(step, message), finished=AT)


def test_a_permanent_failure_is_never_run_again() -> None:
    too_large = failed("SR-001: the records are too large for the judge model (900000 characters)")
    assert not queue.due(too_large, 1, now=T + 86400)


def test_a_host_failure_waits_longer_after_each_failure_in_a_row() -> None:
    limit = failed("DEC-001: You've hit your 5-hour limit · resets 2:30am (Australia/Sydney)")
    assert not queue.due(limit, 1, now=T + 30)
    assert queue.due(limit, 1, now=T + 60)
    assert not queue.due(limit, 3, now=T + 1000)
    assert queue.due(limit, 3, now=T + 1800)
    assert not queue.due(limit, 9, now=T + 3000)       # the wait stops growing at an hour
    assert queue.due(limit, 9, now=T + 3600)
    assert not queue.due(failed("the claude command was not found on this machine"), 0, now=T)


def test_any_other_failure_is_run_again_at_once() -> None:
    assert queue.due(failed("no answer within 120 seconds", step="timeout"), 5, now=T)
    assert queue.due(failed("the delegated session gave no JSON object", step="answer"), 2, now=T)


def test_a_closed_job_is_kept_never_run_again_and_no_failure(repo, monkeypatch) -> None:
    """report-4aae9912: closing writes a ``closed`` result beside a copy of the earlier one."""
    from iaso.understand import files, jobs, worker
    from understand.test_worker_parallel import _job, _enqueue, _setup

    core, dispatcher, applied = _setup(repo, monkeypatch, 1)
    done, failing = _enqueue(core, 2)
    dispatcher.failing_jobs = {failing.id}
    worker.run_once(core, "s1")
    waiting = _job(3)
    queue.enqueue(core, waiting)
    assert not queue.close(core, "s1", done.id, "covered")          # finished ok: nothing to close
    assert queue.close(core, "s1", failing.id, "covered on main")
    assert queue.close(core, "s1", waiting.id, "covered on main")
    assert not queue.close(core, "s1", failing.id, "again")         # already closed
    before = files.results_dir(repo, "s1") / f"{failing.id}.json.before-close"
    assert before.is_file() and "could not be reached" in before.read_text(encoding="utf-8")
    assert jobs.result(core.root, "s1", failing.id).error.message == "covered on main"
    assert queue.failures(core, "s1") == [] and queue.retry_failed(core, "s1") == []
    assert jobs.pending(core.root, "s1") == [] and worker.run_once(core, "s1") == []
    assert jobs.job_path(core.root, "s1", waiting.id).is_file()     # the job file stays
