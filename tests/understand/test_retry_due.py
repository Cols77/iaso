"""report-a7830a1c: which failed jobs the next prompt runs again (queue.due)."""

from __future__ import annotations

import calendar
import time

import pytest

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
    limit = failed("DEC-001: You've hit your 5-hour limit")
    assert not queue.due(limit, 1, now=T + 30)
    assert queue.due(limit, 1, now=T + 60)
    assert not queue.due(limit, 3, now=T + 1000)
    assert queue.due(limit, 3, now=T + 1800)
    assert not queue.due(limit, 9, now=T + 3000)       # the wait stops growing at an hour
    assert queue.due(limit, 9, now=T + 3600)
    assert not queue.due(failed("the claude command was not found on this machine"), 0, now=T)


def test_a_timed_out_job_waits_like_a_host_failure() -> None:
    """The owner, 2026-11-22: the model's own timeout and the job's limit both wait."""
    for step in ("timeout", "deadline"):
        late = failed("no answer within 120 seconds", step=step)
        assert not queue.due(late, 1, now=T + 30)
        assert queue.due(late, 1, now=T + 60)
        assert not queue.due(late, 2, now=T + 60) and queue.due(late, 2, now=T + 300)


def test_a_timeout_keeps_what_names_the_environment() -> None:
    from iaso.contracts import is_infra, timed_out

    plain = timed_out(120, "partial answer {")
    assert (plain.step, plain.message) == ("timeout", "no answer within 120 seconds")
    assert not is_infra(f"{plain.step}: {plain.message}")
    down = timed_out(120, b"retrying...\nAPI Error: You've hit your 5-hour limit")
    assert is_infra(f"{down.step}: {down.message}") and "5-hour limit" in down.message


@pytest.mark.parametrize("said", [
    "Not logged in \u00b7 Please run /login",
    "the claude command is being updated: try again in a minute"])
def test_a_host_that_cannot_answer_now_is_waited_for(said: str) -> None:
    """report-39f53dd5, report-a7830a1c: these counted as the job's own failures."""
    from iaso.contracts import is_infra

    assert is_infra(f"run: {said}") and not queue.due(failed(said), 1, now=T + 30)


def test_any_other_failure_is_run_again_at_once() -> None:
    assert queue.due(failed("the delegated session gave no JSON object", step="answer"), 2, now=T)


def test_a_closed_job_is_kept_never_run_again_and_no_failure(repo, monkeypatch) -> None:
    """report-4aae9912: closing writes a ``closed`` result beside a copy of the earlier one."""
    from iaso.understand import files, jobs, worker
    from understand.test_worker_parallel import _enqueue, _job, _setup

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


def test_a_newer_tidy_replaces_the_older_ones_still_waiting(repo, monkeypatch) -> None:
    """report-4aae9912: tidy reads everything when it runs, so only the newest waiting one does;
    the older ones are closed as replaced and count as no failure."""
    from iaso.understand import files, jobs, worker
    from understand.test_worker_parallel import _enqueue, _setup

    monkeypatch.setattr(worker, "LATEST_ONLY", ("a",))
    core, _dispatcher, applied = _setup(repo, monkeypatch, 1)
    made = _enqueue(core, 3)
    worker.run_once(core, "s1")
    assert applied == [made[2].id]
    for old in made[:2]:
        assert jobs.result(core.root, "s1", old.id).error.message == (
            f"replaced by the newer a job {made[2].id}")
    assert queue.failures(core, "s1") == [] and queue.consecutive_failures(repo, "s1") == 0
    assert files.read_json(files.failures_path(repo, "s1")) in (None, {}) or \
        files.read_json(files.failures_path(repo, "s1"))["consecutive"] == 0


def test_a_limit_that_names_its_reset_waits_for_it() -> None:
    """report-1515dad2: not the growing delay; 10:00Z is 21:00 in Sydney, so 2:30am is 5.5 h on."""
    limit = failed("run: You've hit your 5-hour limit · resets 2:30am (Australia/Sydney)")
    assert not queue.due(limit, 1, now=T + 5 * 3600)
    assert queue.due(limit, 1, now=T + 5.5 * 3600 + 60)


def test_the_wait_grows_with_the_waits_in_a_row() -> None:
    """report-1515dad2: a wait is no counted failure, so the waits are counted on their own."""
    limit = failed("run: You've hit your 5-hour limit")
    assert queue.due(limit, 0, now=T + 60, waits=1)
    assert not queue.due(limit, 0, now=T + 60, waits=2)
    assert queue.due(limit, 0, now=T + 300, waits=2)
