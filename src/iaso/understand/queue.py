"""The job queue (ENGINE): hooks queue and return; the worker runs.

``enqueue`` writes the job file (atomic, idempotent: the same inputs are the same id, so a
retried hook never queues twice, and a job that has a result is not queued again; changed
inputs make a new id) and asks for a worker without waiting for it. Inside a job's own session
(``IASO_JOB``) nothing is queued. The failure side (``failures``, ``retry_failed``,
``consecutive_failures``) reads what the worker wrote."""

from __future__ import annotations

import calendar
import datetime
import os
import re
import shutil
import time
import zoneinfo
from pathlib import Path
from typing import Any

from iaso import background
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


ELSEWHERE_MAX = 3        # checkouts whose jobs one message puts back: a worker starts in each
RESTARTS_MAX = 3         # workers started for a job left with no result, then it is given up


def retry_elsewhere(core: Any, session: str) -> None:
    """``retry_failed`` for this session's judge jobs in the repository's other checkouts, and a
    worker for those left with no result (theirs died): an answer about a branch's version is
    judged there, where this session's hooks never run."""
    from iaso import log
    from iaso.api import open_core

    if core is None or os.environ.get("IASO_JOB"):
        return
    found: list[tuple[float, Path]] = []
    for root in log.sibling_roots(core.paths):
        if files.jobs_dir(root, session).is_dir():
            results = files.results_dir(root, session)
            found.append((results.stat().st_mtime if results.is_dir() else 0.0, root))
    left = ELSEWHERE_MAX
    for _, root in sorted(found):         # the one served longest ago first: each has its turn
        if not left:
            break
        try:
            if _retry(open_core(root), session, judging=True) or _left_waiting(root, session):
                left -= 1
                results = files.results_dir(root, session)
                results.mkdir(exist_ok=True)
                os.utime(results)
        except Exception:  # noqa: BLE001 - a broken checkout never stops the others
            continue


def _left_waiting(root: Path, session: str) -> bool:
    """Start a worker for the judge jobs no live one has; False when there is none. A job whose
    worker died ``RESTARTS_MAX`` times (out of memory) is given up, and that is said once."""
    lock = files.lock_path(root, session)
    if lock.exists() and worker._lock_is_held(root, session, lock) \
            or background.worker_waits(root, session):     # one starting or waiting takes them
        return False
    path = files.session_dir(root, session) / "restarts.json"
    seen = files.read_json(path)
    before = seen if isinstance(seen, dict) else {}
    waiting = {job.id: job for job in jobs.pending(root, session)
               if job.id.startswith("judge-") and before.get(job.id, 0) <= RESTARTS_MAX}
    if not waiting:
        return False
    files.write_json_atomic(path, before | {i: before.get(i, 0) + 1 for i in waiting})
    lost = [job for i, job in waiting.items() if before.get(i, 0) == RESTARTS_MAX]
    if lost:
        ids = dict.fromkeys(str(r.get("id") if isinstance(r, dict) else r) for job in lost
                            for r in job.inputs.get("records") or ())    # a bare job's are ids
        worker.say(root, session, (
            f"iaso: {', '.join(ids) or 'a record'} in {root} is not judged: the judge's worker "
            f"stopped {RESTARTS_MAX} times before it finished, perhaps out of memory. The "
            "owner's answer is kept; the next judge job there takes this one up again. Tell the "
            "owner"))
    if len(lost) == len(waiting):
        return False
    worker.start_detached(root, session)
    return True


def retry_failed(core: Any, session: str) -> list[str]:
    """Queue again the jobs whose result is an error (once per call; the worker runs a
    ``needs`` job before its dependent), when ``due``. Returns the ids put back."""
    return _retry(core, session)


def _retry(core: Any, session: str, *, judging: bool = False) -> list[str]:
    """``judging``: this session's judge jobs alone, no fixer's case."""
    if core is None or os.environ.get("IASO_JOB"):
        return []
    root = Path(core.root)
    from iaso.understand import selfdebug
    if not judging:
        selfdebug.resume_picked(core, session)   # an answered model chooser runs its case again
    again: list[str] = []
    in_row, waits = consecutive_failures(root, session), _waits(root, session)
    own = job_failures(root, session)
    for sid in [session, *(() if judging else _ended(root, session))]:
        for outcome in failures(core, sid):
            if sid != session and not outcome.job.startswith(SELFDEBUG):
                continue            # only a fixer's case is taken over from a gone session
            if judging and not outcome.job.startswith("judge-"):
                continue
            if not due(outcome, in_row, waits=waits) or jobs.load(root, sid, outcome.job) is None:
                continue
            if own.get(outcome.job, 0) >= GIVE_UP:
                continue            # SR-325 EX-5: it has its debug case; asked again for nothing
            if sid != session:      # report-1515dad2: a gone session's waiting selfdebug job
                _adopt(core, session, sid, outcome.job)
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


def _ended(root: Path, session: str) -> list[str]:
    """The sessions whose folder the SessionEnd hook marked: no worker runs their jobs."""
    me = files.session_dir(root, session).name
    # only those holding a fixer's job: a prompt hook reads no other gone session's results
    return [f.parent.name for f in sorted(files.session_dir(root, session).parent.glob(
        "*/ended.json")) if f.parent.name != me
        and next((f.parent / "jobs").glob(f"{SELFDEBUG}*.json"), None) is not None]


SELFDEBUG = "selfdebug-"   # the id prefix of a fixer's job (``understand.selfdebug``)


def _adopt(core: Any, session: str, old: str, job_id: str) -> None:
    """report-1515dad2: a selfdebug job an ended session left waiting runs in this one (the case
    is still open); the old job is closed so no later prompt takes it again."""
    from iaso.understand import selfdebug

    job = jobs.load(Path(core.root), old, job_id)
    new = selfdebug.build(core, session, case=job.inputs.get("case")) \
        if job is not None and job.kind == selfdebug.kind else None
    if new is not None:
        enqueue(core, new)
        close(core, old, job_id, f"taken over by session {session}")
    elif job is not None:   # its case is no longer open: no later prompt looks at it again
        close(core, old, job_id, "its case is no longer open")


def _waits(root: Path, session: str) -> int:
    data = files.read_json(files.failures_path(Path(root), session))
    try:
        return int(data.get("waits") or 0) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        return 0


# report-a7830a1c: a failure the same inputs always meet again; a changed record is a new job
PERMANENT = re.compile(r"too large for the judge model|request is too long", re.I)
HOST_WAIT_S = (60, 300, 1800, 3600)   # by failures in a row: a host that cannot serve now
# report-32b3356c (SR-273 EX-3): an unreachable model waits like a host failure. It stays a
# counted failure (SR-273 EX-10), so it is matched here and not in ``contracts.INFRA``.
UNREACHABLE = re.compile(r"could not be reached", re.I)


def due(outcome: JobResult, in_row: int, now: float | None = None, waits: int = 0) -> bool:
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
    wait = HOST_WAIT_S[min(max(in_row, waits, 1), len(HOST_WAIT_S)) - 1]
    try:
        failed = calendar.timegm(time.strptime(outcome.finished, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return True
    # report-1515dad2: a limit that names its reset waits for it, not for the growing delay
    return (time.time() if now is None else now) >= (reset_at(text, failed) or failed + wait)


RESETS = re.compile(r"resets (\d{1,2})(?::(\d\d))?\s*([ap]m)(?: \(([\w/+-]+)\))?", re.I)


def reset_at(text: str, after: float) -> float | None:
    """When "resets 3:30am (Australia/Sydney)" next happens after ``after`` (a minute later, to
    be sure), or None when the text names no time or a zone that is not known."""
    found = RESETS.search(text)
    if found is None:
        return None
    try:
        zone = zoneinfo.ZoneInfo(found[4]) if found[4] else None
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        return None
    start = datetime.datetime.fromtimestamp(after, zone)
    at = start.replace(hour=int(found[1]) % 12 + 12 * (found[3].lower() == "pm"),
                       minute=int(found[2] or 0), second=0, microsecond=0)
    return (at if at > start else at + datetime.timedelta(days=1)).timestamp() + 60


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
             and jobs.job_path(root, session, p.stem).is_file()]    # not read: some are MBs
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


GIVE_UP = 3     # SR-325 EX-5: one job's failures in a row before no turn end queues it again


def job_failures(root: Path, session: str) -> dict[str, int]:
    """Each failing job's own failures in a row (``jobs`` of ``failures.json``)."""
    data = files.read_json(files.failures_path(Path(root), session))
    raw = data.get("jobs") if isinstance(data, dict) else None
    return {str(k): n for k, n in raw.items() if isinstance(n, int)} \
        if isinstance(raw, dict) else {}


def consecutive_failures(root: Path, session: str) -> int:
    """The ``consecutive`` count of ``failures.json`` (0 when there is no file)."""
    data = files.read_json(files.failures_path(Path(root), session))
    try:
        return int(data.get("consecutive") or 0) if isinstance(data, dict) else 0
    except (TypeError, ValueError):
        return 0
