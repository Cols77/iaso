"""The job queue (ENGINE): hooks queue and return; the worker runs.

``enqueue`` writes the job file (atomic, idempotent: the same inputs are the same id, so a
retried hook never queues twice, and a job that has a result is not queued again; changed
inputs make a new id) and asks for a worker without waiting for it. Inside a job's own session
(``IASO_JOB``) nothing is queued. The failure side (``failures``, ``retry_failed``,
``consecutive_failures``) reads what the worker wrote."""

from __future__ import annotations

import calendar
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from iaso.contracts import Job, JobError, JobResult, is_infra
from iaso.understand import files, jobs, ledger, worker


def enqueue(core: Any, job: Job) -> None:
    if core is None or os.environ.get("IASO_JOB"):
        return None                       # a job never queues jobs (SR-104 EX-2)
    root = Path(core.root)
    path = jobs.job_path(root, job.session, job.id)
    if path.exists():
        if jobs.result(root, job.session, job.id) is not None:
            return None                   # already answered; the inputs are the same
    else:
        stamped = job if job.created else files.make_job(
            job.kind, job.session, job.schema, job.inputs, needs=job.needs,
            created=jobs.now())
        files.write_json_atomic(path, files.job_to_json(stamped))
    worker.start_detached(root, job.session)
    return None


def retry_failed(core: Any, session: str) -> list[str]:
    """Queue again the jobs whose result is an error (once per call; the worker runs a
    ``needs`` job before its dependent), when ``due``. Returns the ids put back."""
    if core is None or os.environ.get("IASO_JOB"):
        return []
    root = Path(core.root)
    from iaso.understand import selfdebug
    selfdebug.resume_picked(core, session)   # an answered model chooser runs its case again
    again: list[str] = []
    in_row = consecutive_failures(root, session)
    for outcome in failures(core, session):
        if not due(outcome, in_row) or jobs.load(root, session, outcome.job) is None:
            continue
        try:
            jobs.result_path(root, session, outcome.job).unlink()
        except OSError:
            continue
        ledger.forget(root, session, outcome.job)
        again.append(outcome.job)
    if again:
        worker.start_detached(root, session)
    return again


# report-a7830a1c: a failure the same inputs always meet again; a changed record is a new job
PERMANENT = re.compile(r"too large for the judge model|request is too long", re.I)
HOST_WAIT_S = (60, 300, 1800, 3600)   # by failures in a row: a host that cannot serve now
# report-32b3356c (SR-273 EX-3): an unreachable model waits like a host failure. It stays a
# counted failure (SR-273 EX-10), so it is matched here and not in ``contracts.INFRA``.
UNREACHABLE = re.compile(r"could not be reached", re.I)


def due(outcome: JobResult, in_row: int, now: float | None = None) -> bool:
    """Whether a failed job is worth running again now: never after a permanent failure; after a
    host failure (``contracts.is_infra``: out of quota, not installed, disk full; or a model
    that could not be reached, ``UNREACHABLE``) or a timeout
    (the model's, step ``timeout``, or the job's own limit, step ``deadline``; the owner,
    2026-11-22) only once the wait for this many failures in a row has passed since it failed;
    any other at once."""
    text = f"{outcome.error.step}: {outcome.error.message}" if outcome.error else ""
    if PERMANENT.search(text):
        return False
    if (not is_infra(text) and not UNREACHABLE.search(text)
            and not text.startswith(("deadline:", "timeout:"))):
        return True
    wait = HOST_WAIT_S[min(max(in_row, 1), len(HOST_WAIT_S)) - 1]
    try:
        failed = calendar.timegm(time.strptime(outcome.finished, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return True
    return (time.time() if now is None else now) - failed >= wait


def failures(core: Any, session: str) -> list[JobResult]:
    """The error results whose job has no ok result, oldest first (the "couldn't check" line);
    a closed job (``close``) is no failure."""
    if core is None:
        return []
    root = Path(core.root)
    folder = files.results_dir(root, session)
    found = [r for p in sorted(folder.glob("*.json")) if folder.is_dir()
             and (r := jobs.result(root, session, p.stem)) is not None and r.status == "error"
             and not (r.error and r.error.step == CLOSED)
             and jobs.load(root, session, p.stem) is not None]
    return sorted(found, key=lambda r: (r.started, r.job))


CLOSED = "closed"


def close(core: Any, session: str, job_id: str, why: str) -> bool:
    """Close a job that is not to run again (report-4aae9912: a gone session's job whose check
    another job covers): its result says ``closed`` and why, so ``retry_failed`` never runs it.
    Nothing is deleted: an earlier result is kept beside it as ``<id>.json.before-close``.
    False when the job is unknown, finished ok, already closed, or a live worker holds the
    session."""
    root = Path(core.root)
    if jobs.load(root, session, job_id) is None:
        return False
    old = jobs.result(root, session, job_id)
    if old is not None and (old.status == "ok" or (old.error and old.error.step == CLOSED)):
        return False
    token = worker.acquire(root, session)
    if token is None:
        return False
    try:
        path = jobs.result_path(root, session, job_id)
        if path.exists():
            shutil.copy2(path, path.with_name(path.name + ".before-close"))
        at = jobs.now()
        jobs.write_result(root, session, JobResult(
            job=job_id, status="error", error=JobError(CLOSED, why), started=at, finished=at))
        ledger.record(root, session, job_id)
    finally:
        worker.release(root, session, token)
    return True


def consecutive_failures(root: Path, session: str) -> int:
    """The ``consecutive`` count of ``failures.json`` (0 when there is no file)."""
    data = files.read_json(files.failures_path(Path(root), session))
    try:
        return int(data.get("consecutive") or 0) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        return 0
